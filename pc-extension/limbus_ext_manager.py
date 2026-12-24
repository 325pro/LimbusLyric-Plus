# -*- coding: utf-8 -*-
"""LimbusLyric outer extension: named fonts + same-title lyric disambiguation.

This module is imported from the packaged ``_internal`` directory by a
hot-patched entry point inside the frozen main module:

    _r9_2_activate_network_metadata_routing()  ->  limbus_ext_manager.install(globals())

It is a pure outer layer:

* Font side: adds a named-font library (save current typography under a name) and
  a one-click switcher, both reachable from the existing "管理字体" entry and from
  a new quick-switch combo next to it.  Nothing in the renderer is rewritten; the
  layer only drives the existing widgets and the existing live-apply hooks.
* Lyric side: tightens candidate selection so a same-title song by another artist
  can no longer silently provide the lyric body, and adds a widened identity-first
  lookup used only after the mature provider chain already failed.

1.15.0 adds an optional SPlayer-Next localhost clock/lyric bridge.  It is a
strictly additive arbitration layer: when SPlayer is not playing, the original
GSMTC snapshot/clock and provider transports keep their existing behaviour.

1.15.1 adds a tiny loopback status/notify server (``bridge_port``, default
14568) so the SPlayer-Next local plugin can show the live connection state and
wake the bridge immediately on track/lyric/play-state changes.

1.15.2 adds the optional "显示语气词/和声" switch.  It keeps interjections,
onomatopoeia and background-harmony rows that the host parser would otherwise
merge through its ``by_time`` duplicate collapse or its 80 ms microburst window,
and it preserves SPlayer-Next ``isBG`` rows when the switch is on.

1.16.0 closes the "SPlayer-Next has no lyric" loop.  The bridge remembers the
local ``track.path``/``track.source`` and an explicit ``lyric_empty`` marker, so
an empty ``/api/lyrics`` answer releases the native multi-provider search.  A
lyric found by that fallback is recorded as a candidate and, after the user
confirms in the panel, exported as standard UTF-8 LRC and written back either
next to the local audio file, into a configured ``localLyric.repoDirs`` folder,
or into a staging folder the user can add to SPlayer-Next.

1.17.0 adds the optional "高潮起伏加大 + 颤抖" layer.  It listens to the same
per-process Windows Core Audio monitor as the host, tracks the short-term surge
against a slow local baseline, and only during a climax temporarily boosts the
entire line's glyph scale plus the lyric shake.  The user's slider values are
restored in ``finally`` on every tick, and SPlayer-Next is followed automatically
while it owns the playback clock.

1.18.0 makes SPlayer-Next a first-class entry in the prompt's player combo
(``DEFAULT_PLAYERS`` / ``panel.players`` / ``panel.player_combo``) and adds the
plugin ``1.1.0`` ``POST /push-lyrics`` channel: the in-player plugin pushes the
lyric the user just selected, the bridge ingests it immediately and bumps its
lyric revision, and the panel then puts it on screen automatically - including
imported tracks that started without any lyric and therefore never filled
``_loaded_song``.
"""

import base64
import copy
import functools
import hmac
import inspect
import io
import json
import math
import os
import random
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import secrets
import sys
import threading
import time
import unicodedata
import uuid
import weakref

EXT_TAG = 'H96EXT'
EXT_VERSION = '1.19.0'

_G = {}
_LOCK = threading.RLock()
_INSTALLED = False
_QT = None
_LOG_MAX_BYTES = 768 * 1024
_LOG_ROTATE_LINES = 32
_LOG_ROTATE_SEC = 30.0
_LOG_LOCK = threading.Lock()
_LOG_STATE = {'lines': 0, 'checked_at': -1e9}
_STATE = {
    'font_patch': False,
    'cache_patch': False,
    'random_patch': False,
    'random_ui': False,
    'line_size_patch': False,
    'line_size_ui': False,
    'char_size_patch': False,
    'char_size_ui': False,
    'mixed_ui': False,
    'identity_patch': False,
    'search_patch': False,
    'quick_switch': False,
    'route_restored': False,
    'splayer_sync': False,
    'splayer_ui': False,
    'splayer_player_option': False,
    'vocalizations_parser': False,
    'vocalizations_ui': False,
    'climax_patch': False,
    'climax_ui': False,
}
# 1.15.2: in-memory copy of the ``show_vocalizations`` section.  The parser hot
# path and the SPlayer formatter read this dictionary only, never the disk.
_SHOW_VOCALIZATIONS = {'enabled': True, 'loaded': False}
_IDENTITY_RETRY_CACHE = {}
_IDENTITY_RETRY_TTL = 90.0


# --------------------------------------------------------------------------------------
# logging
# --------------------------------------------------------------------------------------
def _config_root():
    root = str(_G.get('_CONFIG_ROOT') or '').strip()
    if root:
        return root
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'LimbusLyric')


def log_path():
    return os.path.join(_config_root(), 'ext_manager.log')


def log(context, detail='', exc=None):
    """Append one diagnostic line; never raises.

    The size probe used to run on every line (two syscalls per log call, on the
    renderer hot path).  It now runs at most once every 32 lines or 30 seconds.
    A failed rotation keeps appending to the existing log instead of truncating
    the history the user may still need.
    """
    try:
        stamp = time.strftime('%Y-%m-%d %H:%M:%S')
        row = '%s | %s | %s' % (stamp, EXT_TAG, context)
        if detail:
            row += ' | ' + str(detail)
        if exc is not None:
            row += ' | exc=%r' % (exc,)
        with _LOG_LOCK:
            path = log_path()
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                _LOG_STATE['lines'] = int(_LOG_STATE.get('lines') or 0) + 1
                now = time.monotonic()
                if (_LOG_STATE['lines'] % _LOG_ROTATE_LINES == 0
                        or now - float(_LOG_STATE.get('checked_at') or 0.0) >= _LOG_ROTATE_SEC):
                    _LOG_STATE['checked_at'] = now
                    try:
                        over = os.path.exists(path) and os.path.getsize(path) > _LOG_MAX_BYTES
                    except Exception:
                        over = False
                    if over:
                        try:
                            os.replace(path, path + '.1')
                        except Exception:
                            # Never truncate: a locked target simply keeps growing.
                            pass
                with open(path, 'a', encoding='utf-8') as fh:
                    fh.write(row + '\n')
            except Exception:
                pass
    except Exception:
        pass
    try:
        sink = _G.get('write_error_log')
        if callable(sink):
            sink('H96扩展 · ' + str(context), detail=str(detail or ''), force_sync=False)
    except Exception:
        pass


def _qt():
    """Import the bundled PyQt5 exactly once."""
    global _QT
    if _QT is not None:
        return _QT
    from PyQt5 import QtCore, QtGui, QtWidgets
    _QT = {
        'Qt': QtCore.Qt,
        'QtCore': QtCore,
        'QtGui': QtGui,
        'QtWidgets': QtWidgets,
    }
    return _QT


# --------------------------------------------------------------------------------------
# defensive helpers: Qt slot guard + weak references
# --------------------------------------------------------------------------------------
def _slot_arity(fn):
    """How many positional arguments ``fn`` accepts.

    Returns -1 for ``*args`` callables and ``None`` when the signature cannot be
    read (C/C++ implementors).  PyQt trims the signal arguments for a bare
    Python callable by introspecting it; a ``*args`` wrapper would defeat that,
    so ``_safe_slot`` trims them itself.
    """
    try:
        sig = inspect.signature(fn)
    except Exception:
        return None
    count = 0
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_POSITIONAL:
            return -1
        if param.kind in (inspect.Parameter.POSITIONAL_ONLY,
                          inspect.Parameter.POSITIONAL_OR_KEYWORD):
            count += 1
    return count


def _safe_slot(fn):
    """Wrap a Qt callback so an uncaught Python exception can never reach PyQt.

    An exception escaping a slot makes PyQt5 call ``qFatal``/abort, which kills
    the whole player.  Every callback this extension adds goes through here.
    """
    if not callable(fn):
        return fn
    arity = _slot_arity(fn)

    @functools.wraps(fn)
    def _guarded(*args, **kwargs):
        try:
            if arity is None or arity < 0:
                return fn(*args, **kwargs)
            if arity == 0:
                return fn()
            return fn(*args[:arity], **kwargs)
        except Exception as exc:
            try:
                log('界面回调异常', detail='fn=%s' % (getattr(fn, '__name__', None) or '?'),
                    exc=exc)
            except Exception:
                pass
            return None

    return _guarded


def _weak(obj):
    """weakref when possible, otherwise the object itself (never raises)."""
    if obj is None:
        return None
    try:
        return weakref.ref(obj)
    except TypeError:
        return obj


def _deref(obj):
    """Resolve a ``_weak`` slot; tolerate a plain object stored by old callers."""
    if obj is None:
        return None
    try:
        if isinstance(obj, weakref.ReferenceType):
            return obj()
    except Exception:
        return None
    return obj


# --------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------
def _clean_impl(value):
    fn = _G.get('_clean_name')
    if callable(fn):
        try:
            return fn(value)
        except Exception:
            pass
    return re.sub(r'[\s\-–—－_·•\.\(\)（）\[\]【】]+', '', str(value or '').lower().strip())


_clean_cached = functools.lru_cache(maxsize=8192)(_clean_impl)


def _clean(value):
    try:
        return _clean_cached(value)
    except TypeError:
        # unhashable input (list/dict): keep the old tolerant behaviour
        return _clean_impl(value)


def _artist_alias_match(wanted, actual):
    fn = _G.get('_artist_alias_match')
    if callable(fn):
        try:
            return bool(fn(wanted, actual)[0])
        except Exception:
            pass
    a, b = _clean(wanted), _clean(actual)
    if not a or not b:
        return False
    return a == b or (min(len(a), len(b)) >= 3 and (a in b or b in a))


def _artist_text(row):
    fn = _G.get('_artist_text')
    if callable(fn):
        try:
            return str(fn(row) or '')
        except Exception:
            pass
    return ''


def _title_variants(song):
    fn = _G.get('_h91_song_variants')
    if callable(fn):
        try:
            rows = [str(v) for v in fn(song) if str(v or '').strip()]
            if rows:
                return rows
        except Exception:
            pass
    text = str(song or '').strip()
    return [text] if text else []


def _title_score(song, candidate_title):
    """Title agreement score.

    The frozen helper normalizes to ``[0-9a-z] + CJK + kana + Hangul`` only, so any
    other script (Cyrillic, Greek, Thai, Arabic ...) collapses to an empty string and
    it reports "no match" for a perfectly correct row.  Keep its verdict when it does
    match, and fall back to a Unicode-aware comparison otherwise.
    """
    fn = _G.get('_h95f2_title_score')
    base = None
    if callable(fn):
        try:
            base = int(fn(song, candidate_title))
        except Exception:
            base = None
    if base is not None and base >= 0:
        return base
    candidate = _title_norm(candidate_title)
    if not candidate:
        return base if base is not None else -1000000
    best = -1000000
    for variant in _title_variants(song):
        target = _title_norm(variant)
        if not target:
            continue
        if target == candidate:
            best = max(best, 170)
        elif target in candidate or candidate in target:
            best = max(best, 92)
    if best >= 0:
        return best
    return base if base is not None else -1000000


def _duration_score(candidate_ms, expected_ms):
    fn = _G.get('_h91_duration_score')
    if callable(fn):
        try:
            return int(fn(candidate_ms, expected_ms))
        except Exception:
            pass
    return 0


def _duration_tight(candidate_ms, expected_ms):
    """Tight version tolerance used only when the artist credit does not match."""
    try:
        c = int(candidate_ms or 0)
        e = int(expected_ms or 0)
    except Exception:
        return False
    if c <= 0 or e <= 0:
        return False
    return abs(c - e) <= max(2500, int(max(c, e) * 0.015))


# --------------------------------------------------------------------------------------
# named font store
# --------------------------------------------------------------------------------------
def named_fonts_path():
    return os.path.join(_config_root(), 'named_fonts.json')


def _read_json(path, default):
    try:
        with open(path, 'r', encoding='utf-8-sig') as fh:
            data = json.load(fh)
        return data
    except Exception:
        return default


def _write_json_atomic(path, payload):
    """Write ``payload`` through a unique temp file and ``os.replace``.

    A single fixed ``<path>.tmp`` collided whenever two threads wrote at once,
    and Windows returns ``PermissionError`` while an antivirus/indexer still
    holds the target open.  Each attempt therefore uses a pid+tid+uuid name and
    is retried a few times with a short backoff; a failed attempt never leaves
    its temp file behind.
    """
    directory = os.path.dirname(path) or '.'
    os.makedirs(directory, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    last_exc = None
    for attempt in range(3):
        tmp = '%s.%d.%d.%s.tmp' % (
            path, os.getpid(), threading.get_ident(), uuid.uuid4().hex[:10])
        try:
            with open(tmp, 'w', encoding='utf-8') as fh:
                fh.write(text)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except Exception:
                    pass
            os.replace(tmp, path)
            return True
        except Exception as exc:
            last_exc = exc
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass
            if attempt < 2:
                try:
                    time.sleep(0.05 * (attempt + 1) + random.uniform(0.0, 0.03))
                except Exception:
                    pass
    log('JSON 原子写入失败', detail='path=%s | attempts=3' % path, exc=last_exc)
    if last_exc is not None:
        raise last_exc
    return False


def load_named_fonts():
    data = _read_json(named_fonts_path(), {'schema': 1, 'fonts': []})
    rows = data.get('fonts') if isinstance(data, dict) else data
    out = []
    for row in list(rows or []):
        if not isinstance(row, dict):
            continue
        family = str(row.get('family') or '').strip()
        name = str(row.get('name') or '').strip()
        if not family or not name:
            continue
        rec = {
            'name': name,
            'family': family,
            'size': _as_int(row.get('size'), 0),
            'bold': bool(row.get('bold', True)),
            'italic': bool(row.get('italic', False)),
            'stroke_width': _as_int(row.get('stroke_width'), -1),
            'spacing': _as_int(row.get('spacing'), -1),
            'updated': _as_int(row.get('updated'), 0),
        }
        out.append(rec)
    return out


def save_named_fonts(rows):
    payload = {'schema': 1, 'fonts': list(rows or []), 'saved_at': int(time.time())}
    _write_json_atomic(named_fonts_path(), payload)


def _as_int(value, default=0):
    try:
        return int(value)
    except Exception:
        return default


def capture_panel_font(panel):
    """Capture the current global typography (font only, not colours)."""
    row = {'family': '', 'size': 0, 'bold': True, 'italic': False,
           'stroke_width': -1, 'spacing': -1}
    try:
        row['family'] = str(panel.font_combo.currentFont().family() or '').strip()
    except Exception:
        pass
    try:
        row['size'] = int(panel.font_size.value())
    except Exception:
        pass
    try:
        row['bold'] = bool(panel.font_bold_check.isChecked())
    except Exception:
        pass
    try:
        row['italic'] = bool(panel.font_italic_check.isChecked())
    except Exception:
        pass
    try:
        row['stroke_width'] = int(panel.stroke_spin.value())
    except Exception:
        pass
    try:
        row['spacing'] = int(panel.spacing_spin.value())
    except Exception:
        pass
    return row


def describe_named_font(rec):
    bits = [str(rec.get('family') or '')]
    if rec.get('size'):
        bits.append('%dpx' % int(rec['size']))
    marks = ''
    if rec.get('bold'):
        marks += 'B'
    if rec.get('italic'):
        marks += 'I'
    if marks:
        bits.append(marks)
    return '%s — %s' % (rec.get('name') or '', ' '.join(x for x in bits if x))


def _private_font_files():
    root = str(_G.get('CUSTOM_FONT_ROOT') or '')
    if not root or not os.path.isdir(root):
        return []
    try:
        names = sorted(os.listdir(root))
    except Exception:
        return []
    return [os.path.join(root, name) for name in names
            if os.path.splitext(name)[1].lower() in ('.ttf', '.otf', '.ttc')]


_FONT_LOCK = threading.RLock()
_FONT_REGISTRY = {'dir_stamp': None, 'entries': {}}


def _font_dir_stamp():
    root = str(_G.get('CUSTOM_FONT_ROOT') or '')
    try:
        st = os.stat(root)
        return (str(root), int(st.st_mtime_ns))
    except Exception:
        return (str(root), None)


def _font_file_key(path):
    try:
        st = os.stat(path)
        return (str(path), int(st.st_size), int(st.st_mtime_ns))
    except Exception:
        return (str(path), -1, -1)


def _register_private_fonts(panel=None, refresh=True):
    """Add the app-private fonts to this process' QFontDatabase, additively.

    The packaged ``_reload_custom_application_fonts`` removes every application font
    before re-adding them; on this build the re-add silently fails for the large
    CJK fonts, which leaves the process without any private font.  Registration here
    never removes anything, so it can only add capability.

    ``addApplicationFont`` is expensive and leaks one registration per call, so a
    ``(path, size, mtime)`` ledger skips files already registered.  The ledger is
    dropped whenever the font directory's own mtime changes, which is what an
    import/delete does.
    """
    q = _qt()
    db = q['QtGui'].QFontDatabase
    files = _private_font_files()
    added = 0
    if files:
        dir_stamp = _font_dir_stamp()
        with _FONT_LOCK:
            if dir_stamp != _FONT_REGISTRY.get('dir_stamp'):
                _FONT_REGISTRY['entries'] = {}
                _FONT_REGISTRY['dir_stamp'] = dir_stamp
            entries = _FONT_REGISTRY['entries']
            live_paths = {str(path) for path in files}
            for stale in [key for key in entries if key[0] not in live_paths]:
                entries.pop(stale, None)
            for path in files:
                key = _font_file_key(path)
                if key in entries:
                    continue
                try:
                    if int(db.addApplicationFont(path)) >= 0:
                        added += 1
                        entries[key] = time.monotonic()
                except Exception:
                    continue
    if refresh and panel is not None:
        refresh_fn = getattr(panel, '_refresh_font_combo_database', None)
        if callable(refresh_fn):
            _invalidate_family_index(getattr(panel, 'font_combo', None))
            try:
                refresh_fn()
            except Exception:
                pass
    if files and added:
        log('私有字体已注册', detail='files=%d | added=%d | cached=%d | root=%s' % (
            len(files), added,
            max(0, len(_FONT_REGISTRY.get('entries') or {}) - added),
            str(_G.get('CUSTOM_FONT_ROOT') or '')))
    return added, len(files)


def _saved_config_font_family():
    try:
        path = str(_G.get('CONFIG_FILE') or '')
        if not path or not os.path.isfile(path):
            return ''
        data = _read_json(path, {})
        settings = (data or {}).get('settings') if isinstance(data, dict) else {}
        return str((settings or {}).get('font_family') or '').strip()
    except Exception:
        return ''


def _apply_live_style(panel, reason):
    try:
        if hasattr(panel, '_on_font_face_style_changed'):
            panel._on_font_face_style_changed()
    except Exception:
        pass
    try:
        if hasattr(panel, '_apply_active_visual_style_live'):
            panel._apply_active_visual_style_live(reason=reason)
    except Exception:
        pass
    try:
        if hasattr(panel, '_schedule_config_save'):
            panel._schedule_config_save()
    except Exception:
        pass


@_safe_slot
def _prepare_fonts(panel):
    """Startup: make sure the private fonts are registered before the saved font is resolved."""
    combo = getattr(panel, 'font_combo', None)
    if combo is None:
        return
    try:
        previous_index = int(combo.currentIndex())
    except Exception:
        previous_index = -1
    added, total = _register_private_fonts(panel, refresh=False)
    saved = _saved_config_font_family()
    saved_index = _combo_family_index(combo, saved) if saved else -1
    refresh = getattr(panel, '_refresh_font_combo_database', None)
    if callable(refresh) and saved_index < 0:
        # The family may only appear after the list is rebuilt; rebuild once, then
        # put the previous selection back if it still cannot be found.
        _invalidate_family_index(combo)
        try:
            refresh()
        except Exception:
            pass
        saved_index = _combo_family_index(combo, saved) if saved else -1
        if saved_index < 0 and previous_index >= 0:
            try:
                combo.setCurrentIndex(previous_index)
            except Exception:
                pass
    changed = False
    if saved_index >= 0:
        try:
            changed = int(combo.currentIndex()) != int(saved_index)
            if changed:
                combo.setCurrentIndex(saved_index)
        except Exception:
            changed = False
    current = ''
    try:
        current = str(combo.currentFont().family() or '')
    except Exception:
        pass
    restored = bool(saved) and _clean(current) == _clean(saved)
    # Only touch the renderer when the selection really moved: an unnecessary
    # live-apply during panel startup can collide with the panel's own first style pass.
    if changed and restored:
        _apply_live_style(panel, 'startup-font-restore')
    log('启动字体准备', detail=(
        'files=%d | registered=%d | saved=%s | saved_found=%d | current=%s | restored=%d') % (
        total, added, saved or '-', 1 if saved_index >= 0 else 0, current or '-',
        1 if restored else 0))


def _invalidate_family_index(combo):
    """Drop the ``{clean_name: index}`` cache after the combo's items were rebuilt."""
    try:
        if combo is not None:
            combo._ext_family_index_cache = None
    except Exception:
        pass


def _combo_family_index(combo, family):
    """Index of the combo item that displays ``family`` (exact, cleaned comparison).

    The combo can hold hundreds of families and this runs on every quick-switch
    refresh; building the cleaned lookup once per item count avoids re-cleaning
    the whole list each time.  A first/middle/last text sample guards against a
    same-size rebuild that changed the content mid-list.
    """
    target = _clean(family)
    if not target or combo is None:
        return -1
    try:
        count = int(combo.count())
    except Exception:
        return -1
    sample = None
    if count > 0:
        try:
            sample = (combo.itemText(0), combo.itemText(count // 2), combo.itemText(count - 1))
        except Exception:
            sample = None
    cache = getattr(combo, '_ext_family_index_cache', None)
    if (isinstance(cache, dict) and cache.get('count') == count
            and cache.get('sample') == sample and isinstance(cache.get('map'), dict)):
        return int(cache['map'].get(target, -1))
    mapping = {}
    for i in range(count):
        try:
            text = _clean(combo.itemText(i))
        except Exception:
            continue
        if text and text not in mapping:
            mapping[text] = i
    try:
        combo._ext_family_index_cache = {'count': count, 'sample': sample, 'map': mapping}
    except Exception:
        pass
    return int(mapping.get(target, -1))


def _ensure_family_in_combo(panel, family):
    """Combo index for ``family``, reloading the private font library at most once."""
    combo = getattr(panel, 'font_combo', None)
    if combo is None:
        return -1
    index = _combo_family_index(combo, family)
    if index >= 0:
        return index
    added, total = _register_private_fonts(panel, refresh=False)
    log('命名字体补载私有字体', detail='family=%s | files=%d | registered=%d' % (
        family, total, added))
    refresh = getattr(panel, '_refresh_font_combo_database', None)
    if callable(refresh):
        _invalidate_family_index(combo)
        try:
            refresh(family)
        except Exception:
            try:
                refresh()
            except Exception:
                pass
    return _combo_family_index(combo, family)


def _family_is_present(panel, family):
    return _combo_family_index(getattr(panel, 'font_combo', None), family) >= 0


def apply_named_font(panel, rec, source='dialog', notify=False):
    """Apply a saved font to the panel and refresh the live lyric style.

    A saved font whose family cannot be resolved any more must never silently
    replace the user's current typography with a system fallback: the previous
    selection is kept and the user is told what to do.
    """
    if not isinstance(rec, dict):
        return False, '配置无效'
    family = str(rec.get('family') or '').strip()
    if not family:
        return False, '命名字体缺少字体名称'
    combo = getattr(panel, 'font_combo', None)
    if combo is None:
        return False, '当前面板没有字体选择器'
    try:
        previous_index = int(combo.currentIndex())
    except Exception:
        previous_index = -1
    index = _ensure_family_in_combo(panel, family)
    if index < 0:
        message = ('命名字体「%s」使用的字体「%s」当前没有加载，已保持原字体。'
                   '请到「管理字体 → 已导入字体文件」重新导入该字体，或重新保存这个命名字体。'
                   % (rec.get('name') or family, family))
        log('命名字体字体缺失', detail='name=%s | family=%s | action=keep-current' % (
            rec.get('name') or '', family))
        try:
            panel.status.setText('状态：' + message)
        except Exception:
            pass
        if notify:
            _warn(panel, '命名字体不可用', message)
        return False, '字体未加载'
    try:
        combo.setCurrentIndex(index)
    except Exception as exc:
        log('命名字体切换失败', detail='family=%s' % family, exc=exc)
        return False, '无法切换到该字体'
    actual = family
    try:
        actual = str(combo.currentFont().family() or family)
    except Exception:
        pass
    if _clean(actual) != _clean(family):
        try:
            if previous_index >= 0:
                combo.setCurrentIndex(previous_index)
        except Exception:
            pass
        log('命名字体落地校验失败', detail='family=%s | actual=%s | action=restore-previous' % (
            family, actual))
        message = '字体「%s」未能真正切换到「%s」，已保持原字体。' % (family, actual)
        try:
            panel.status.setText('状态：' + message)
        except Exception:
            pass
        if notify:
            _warn(panel, '命名字体不可用', message)
        return False, '字体不可用'
    for key, attr in (('size', 'font_size'), ('stroke_width', 'stroke_spin'),
                      ('spacing', 'spacing_spin')):
        value = _as_int(rec.get(key), -1)
        widget = getattr(panel, attr, None)
        if value < 0 or widget is None:
            continue
        try:
            widget.setValue(value)
        except Exception:
            pass
    try:
        if hasattr(panel, 'font_bold_check'):
            panel.font_bold_check.setChecked(bool(rec.get('bold', True)))
    except Exception:
        pass
    try:
        if hasattr(panel, 'font_italic_check'):
            panel.font_italic_check.setChecked(bool(rec.get('italic', False)))
    except Exception:
        pass
    note = ''
    try:
        if hasattr(panel, '_on_font_face_style_changed'):
            panel._on_font_face_style_changed()
    except Exception as exc:
        log('命名字体即时预览失败', exc=exc)
    applied_live = False
    try:
        if hasattr(panel, '_apply_active_visual_style_live'):
            panel._apply_active_visual_style_live(reason='named-font')
            applied_live = True
    except Exception as exc:
        log('命名字体实时应用失败', exc=exc)
    try:
        if hasattr(panel, '_schedule_config_save'):
            panel._schedule_config_save()
    except Exception:
        pass
    style = getattr(panel, '_active_song_style', {}) or {}
    if isinstance(style, dict) and str(style.get('font_family') or '').strip():
        note += '（当前单曲有单独字体设置，可在单曲 DIY 中恢复全局）'
    try:
        panel.status.setText('状态：已一键切换字体「%s」%s' % (rec.get('name') or actual, note))
    except Exception:
        pass
    log('命名字体已应用', detail='name=%s | family=%s | actual=%s | live=%d | source=%s' % (
        rec.get('name') or '', family, actual, 1 if applied_live else 0, source))
    return True, note


def _warn(panel, title, text):
    try:
        q = _qt()
        q['QtWidgets'].QMessageBox.warning(panel, str(title), str(text))
    except Exception:
        pass


def _restore_saved_font(panel):
    """Cold start: the packaged app may resolve the saved private-font before it is loaded."""
    try:
        path = str(_G.get('CONFIG_FILE') or '')
        if not path or not os.path.isfile(path):
            return
        data = _read_json(path, {})
        settings = (data or {}).get('settings') if isinstance(data, dict) else {}
        family = str((settings or {}).get('font_family') or '').strip()
        if not family:
            return
        combo = getattr(panel, 'font_combo', None)
        if combo is None:
            return
        current = ''
        try:
            current = str(combo.currentFont().family() or '')
        except Exception:
            pass
        if _clean(current) == _clean(family):
            return
        if not _family_is_present(panel, family):
            log('冷启动保存字体未恢复', detail='family=%s | current=%s | reason=not-loaded' % (
                family, current))
            return
        index = _ensure_family_in_combo(panel, family)
        if index < 0:
            return
        combo.setCurrentIndex(index)
        actual = ''
        try:
            actual = str(combo.currentFont().family() or '')
        except Exception:
            pass
        if _clean(actual) != _clean(family):
            log('冷启动保存字体恢复被拒绝', detail='family=%s | actual=%s' % (family, actual))
            return
        try:
            if hasattr(panel, '_on_font_face_style_changed'):
                panel._on_font_face_style_changed()
        except Exception:
            pass
        try:
            if hasattr(panel, '_apply_active_visual_style_live'):
                panel._apply_active_visual_style_live(reason='cold-start-font-restore')
        except Exception:
            pass
        try:
            if hasattr(panel, '_schedule_config_save'):
                panel._schedule_config_save()
        except Exception:
            pass
        log('冷启动保存字体已恢复', detail='family=%s | fallback_was=%s' % (family, current))
    except Exception as exc:
        log('冷启动保存字体恢复失败', exc=exc)


def _post_init(panel):
    try:
        # Keep the active panel reachable even when the 动态 card has no anchor:
        # the climax keep-alive uses it to resolve the current player process.
        _CLIMAX_FX_UI['panel'] = _weak(panel)
    except Exception:
        pass
    try:
        _install_quick_switch(panel)
    except Exception as exc:
        log('初始化一键切换字体失败', exc=exc)
    try:
        _install_random_scope_ui(panel)
    except Exception as exc:
        log('初始化随机范围按钮失败', exc=exc)
    try:
        _cleanup_legacy_author_footer(panel)
    except Exception as exc:
        log('初始化官网发布页入口失败', exc=exc)
    try:
        _install_community_manager(panel)
    except Exception as exc:
        log('初始化可选插件管理失败', exc=exc)
    try:
        _install_typography_hierarchy_ui(panel)
    except Exception as exc:
        log('初始化字幕字号层级控件失败', exc=exc)
    try:
        _install_min_line_stay_ui(panel)
    except Exception as exc:
        log('初始化每句最小出场停留控件失败', exc=exc)
    try:
        _install_mixed_source_ui(panel)
    except Exception as exc:
        log('初始化混合词源控件失败', exc=exc)
    try:
        _install_splayer_direct_ui(panel)
    except Exception as exc:
        log('初始化SPlayer直连开关失败', exc=exc)
    try:
        _install_vocalizations_ui(panel)
    except Exception as exc:
        log('初始化语气词/和声开关失败', exc=exc)
    try:
        _install_climax_fx_ui(panel)
    except Exception as exc:
        log('初始化高潮加大颤抖控件失败', exc=exc)
    try:
        q = _qt()
        q['QtCore'].QTimer.singleShot(1200, _safe_slot(lambda p=panel: _prepare_fonts(p)))
        q['QtCore'].QTimer.singleShot(4000, _safe_slot(lambda p=panel: _restore_saved_font(p)))
    except Exception as exc:
        log('启动字体准备计时器安装失败', exc=exc)


# --------------------------------------------------------------------------------------
# UI: font manager dialog
# --------------------------------------------------------------------------------------
def _layout_slot(widget):
    """``(layout, index)`` of ``widget`` inside its parent, cached per parent.

    The six panel installers used to run a full ``findChildren(QLayout)`` walk
    each (six whole-tree scans during panel construction).  The first lookup now
    fills a slot cache for **every** widget of the parent in one walk, so the
    later anchors are served from memory.
    """
    if widget is None:
        return None, -1
    q = _qt()
    Widgets = q['QtWidgets']
    try:
        parent = widget.parentWidget()
    except Exception:
        parent = None
    if parent is None:
        return None, -1
    cache = getattr(parent, '_ext_layout_slot_cache', None)
    if not isinstance(cache, dict):
        cache = {}
        try:
            parent._ext_layout_slot_cache = cache
        except Exception:
            return None, -1
    key = id(widget)
    hit = cache.get(key)
    if hit is not None:
        lay, index = hit
        try:
            item = lay.itemAt(index)
            if item is not None and item.widget() is widget:
                return lay, index
        except Exception:
            pass
        # The layout is known; only the index moved after a sibling insertion.
        # Re-index inside that one layout instead of rescanning the whole tree.
        try:
            for i in range(lay.count()):
                item = lay.itemAt(i)
                if item is not None and item.widget() is widget:
                    cache[key] = (lay, i)
                    return lay, i
        except Exception:
            pass
        cache.pop(key, None)
    try:
        layouts = list(parent.findChildren(Widgets.QLayout))
    except Exception:
        layouts = []
    for lay in layouts:
        try:
            for i in range(lay.count()):
                item = lay.itemAt(i)
                child = item.widget() if item is not None else None
                if child is not None and id(child) not in cache:
                    cache[id(child)] = (lay, i)
        except Exception:
            continue
    return cache.get(key, (None, -1))


def _layout_containing(widget):
    layout, _index = _layout_slot(widget)
    return layout


def _insert_after(anchor, widgets):
    """Insert ``widgets`` directly after ``anchor`` (shared UI insertion path).

    The historical installers call :func:`_insert_widgets_near`; this alias keeps
    the newer SPlayer surface on the exact same layout-slot cache and failure
    behaviour instead of growing a second insertion implementation.
    """
    return _insert_widgets_near(anchor, widgets)


def _insert_widgets_near(anchor, widgets, before=False):
    """Insert ``widgets`` next to ``anchor`` in the anchor's own layout.

    Returns True on success.  This is the single shared insertion path for the
    extension-added combo/checkbox/button widgets.
    """
    widgets = [w for w in widgets if w is not None]
    if not widgets:
        return False
    layout, index = _layout_slot(anchor)
    if layout is None:
        return False
    try:
        if index < 0:
            for w in widgets:
                layout.addWidget(w)
            return True
        position = index if before else index + 1
        for w in widgets:
            layout.insertWidget(position, w)
            position += 1
        return True
    except Exception as exc:
        log('插入扩展控件失败', detail='anchor=%r' % (anchor,), exc=exc)
        return False


def _open_log():
    q = _qt()
    path = log_path()
    try:
        q['QtGui'].QDesktopServices.openUrl(q['QtCore'].QUrl.fromLocalFile(log_path()))
    except Exception as exc:
        log('打开扩展日志失败', detail=path, exc=exc)


def _imported_font_rows():
    root = str(_G.get('CUSTOM_FONT_ROOT') or '').strip()
    if not root or not os.path.isdir(root):
        return []
    try:
        paths = [x for x in sorted(os.listdir(root))
                 if os.path.splitext(x)[1].lower() in ('.ttf', '.otf', '.ttc')]
    except Exception:
        return []
    return [os.path.join(root, name) for name in paths]


def manage_fonts_dialog(panel):
    """Replacement for ControlPanel.manage_custom_fonts.

    Keeps the original imported-font management and adds the named-font library
    plus the one-click switch action.
    """
    q = _qt()
    Widgets = q['QtWidgets']
    Qt = q['Qt']
    dlg = Widgets.QDialog(panel)
    dlg.setWindowTitle('字体管理 · 命名字体与已导入字体')
    dlg.setMinimumSize(660, 470)
    lay = Widgets.QVBoxLayout(dlg)
    tabs = Widgets.QTabWidget()
    lay.addWidget(tabs, 1)

    # ---- tab 1: named fonts -----------------------------------------------------
    named_page = Widgets.QWidget()
    named_lay = Widgets.QVBoxLayout(named_page)
    named_hint = Widgets.QLabel(
        '「命名字体」保存的是整套字体设置（字体、字号、粗体、斜体、描边宽度、字距），'
        '保存后可以一键切换，并且会写进顶部「一键切换字体」下拉框。')
    named_hint.setWordWrap(True)
    named_lay.addWidget(named_hint)
    named_list = Widgets.QListWidget()
    named_lay.addWidget(named_list, 1)
    named_rows = load_named_fonts()

    def named_refresh():
        named_list.clear()
        for rec in named_rows:
            missing = not _family_is_present(panel, rec.get('family'))
            item = Widgets.QListWidgetItem(describe_named_font(rec)
                                           + ('    ⚠ 字体未加载' if missing else ''))
            item.setData(Qt.UserRole, str(rec.get('name') or ''))
            item.setToolTip('字体：%s\n字号：%s\n粗体：%s  斜体：%s\n描边宽度：%s  字距：%s%s' % (
                rec.get('family') or '',
                rec.get('size') or '跟随全局',
                '是' if rec.get('bold') else '否',
                '是' if rec.get('italic') else '否',
                rec.get('stroke_width') if int(rec.get('stroke_width') or -1) >= 0 else '跟随全局',
                rec.get('spacing') if int(rec.get('spacing') or -1) >= 0 else '跟随全局',
                '\n\n⚠ 该字体当前未加载：请到「已导入字体文件」重新导入或点「重新加载字体库」'
                if missing else '',
            ))
            named_list.addItem(item)
        if not named_rows:
            named_list.addItem('还没有命名字体：先在「字幕」页调好字体，再点下面的「新建命名字体」。')

    def current_rec():
        item = named_list.currentItem()
        name = str(item.data(Qt.UserRole) or '') if item is not None else ''
        for rec in named_rows:
            if str(rec.get('name') or '') == name:
                return rec
        return None

    def apply_current(close=False):
        rec = current_rec()
        if rec is None:
            Widgets.QMessageBox.information(dlg, '请选择', '请先在列表里选择一个命名字体。')
            return
        ok, _note = apply_named_font(panel, rec, source='font-manager', notify=True)
        if ok and close:
            dlg.accept()

    def create_named():
        row = capture_panel_font(panel)
        family = str(row.get('family') or '').strip()
        if not family:
            Widgets.QMessageBox.warning(dlg, '无法保存', '当前没有可用的字体名称。')
            return
        name, ok = Widgets.QInputDialog.getText(
            dlg, '新建命名字体', '给当前这套字体起一个名字：', text=family)
        if not ok:
            return
        name = str(name or '').strip()
        if not name:
            return
        for rec in list(named_rows):
            if str(rec.get('name') or '') != name:
                continue
            if Widgets.QMessageBox.question(
                    dlg, '覆盖命名字体', '已存在同名命名字体「%s」，覆盖吗？' % name,
                    Widgets.QMessageBox.Yes | Widgets.QMessageBox.No,
                    Widgets.QMessageBox.No) != Widgets.QMessageBox.Yes:
                return
            named_rows.remove(rec)
        row['name'] = name
        row['updated'] = int(time.time())
        named_rows.append(row)
        save_named_fonts(named_rows)
        named_refresh()
        for i in range(named_list.count()):
            item = named_list.item(i)
            if str(item.data(Qt.UserRole) or '') == name:
                named_list.setCurrentRow(i)
                break
        try:
            panel.status.setText('状态：已保存命名字体「%s」' % name)
        except Exception:
            pass
        log('命名字体已保存', detail='name=%s | family=%s | size=%s' % (name, family, row.get('size')))
        _refresh_quick_switch(panel)

    def update_named():
        rec = current_rec()
        if rec is None:
            return
        row = capture_panel_font(panel)
        row['name'] = str(rec.get('name') or '')
        row['updated'] = int(time.time())
        named_rows[named_rows.index(rec)] = row
        save_named_fonts(named_rows)
        named_refresh()
        try:
            panel.status.setText('状态：已用当前字体更新「%s」' % row['name'])
        except Exception:
            pass
        log('命名字体已更新', detail='name=%s | family=%s' % (row['name'], row.get('family')))
        _refresh_quick_switch(panel)

    def rename_named():
        rec = current_rec()
        if rec is None:
            return
        old = str(rec.get('name') or '')
        new, ok = Widgets.QInputDialog.getText(dlg, '重命名命名字体', '新名称：', text=old)
        if not ok:
            return
        new = str(new or '').strip()
        if not new or new == old:
            return
        for other in named_rows:
            if other is not rec and str(other.get('name') or '') == new:
                Widgets.QMessageBox.warning(dlg, '名称重复', '该命名字体名称已存在。')
                return
        rec['name'] = new
        rec['updated'] = int(time.time())
        save_named_fonts(named_rows)
        named_refresh()
        try:
            panel.status.setText('状态：命名字体已重命名为「%s」' % new)
        except Exception:
            pass
        _refresh_quick_switch(panel)

    def delete_named():
        rec = current_rec()
        if rec is None:
            return
        name = str(rec.get('name') or '')
        if Widgets.QMessageBox.question(
                dlg, '删除命名字体', '确定删除命名字体「%s」吗？' % name,
                Widgets.QMessageBox.Yes | Widgets.QMessageBox.No,
                Widgets.QMessageBox.No) != Widgets.QMessageBox.Yes:
            return
        named_rows.remove(rec)
        save_named_fonts(named_rows)
        named_refresh()
        try:
            panel.status.setText('状态：已删除命名字体「%s」' % name)
        except Exception:
            pass
        _refresh_quick_switch(panel)

    named_buttons = Widgets.QHBoxLayout()
    apply_btn = Widgets.QPushButton('一键应用')
    apply_btn.setDefault(True)
    apply_btn.setToolTip('立即把选中的命名字体应用到歌词（也可直接双击列表项）')
    create_btn = Widgets.QPushButton('新建命名字体')
    update_btn = Widgets.QPushButton('覆盖更新')
    rename_btn = Widgets.QPushButton('重命名')
    delete_btn = Widgets.QPushButton('删除')
    for btn in (apply_btn, create_btn, update_btn, rename_btn, delete_btn):
        named_buttons.addWidget(btn)
    named_buttons.addStretch()
    named_lay.addLayout(named_buttons)
    apply_btn.clicked.connect(_safe_slot(lambda: apply_current(False)))
    create_btn.clicked.connect(_safe_slot(create_named))
    update_btn.clicked.connect(_safe_slot(update_named))
    rename_btn.clicked.connect(_safe_slot(rename_named))
    delete_btn.clicked.connect(_safe_slot(delete_named))
    named_list.itemDoubleClicked.connect(_safe_slot(lambda *_: apply_current(True)))
    named_refresh()
    tabs.addTab(named_page, '命名字体')

    # ---- tab 2: imported font files --------------------------------------------
    files_page = Widgets.QWidget()
    files_lay = Widgets.QVBoxLayout(files_page)
    files_hint = Widgets.QLabel(
        '这些字体只保存在 LimbusLyric 的私有目录，不会安装到 Windows。'
        '删除后立即重新加载应用字体库。')
    files_hint.setWordWrap(True)
    files_lay.addWidget(files_hint)
    files_list = Widgets.QListWidget()
    files_lay.addWidget(files_list, 1)

    def files_refresh():
        files_list.clear()
        paths = _imported_font_rows()
        for path in paths:
            item = Widgets.QListWidgetItem(os.path.basename(path))
            item.setData(Qt.UserRole, str(path))
            try:
                item.setToolTip('%s\n%.1f KB' % (path, os.path.getsize(path) / 1024.0))
            except Exception:
                pass
            files_list.addItem(item)
        if not paths:
            files_list.addItem('尚未导入自定义字体')

    def files_open_dir():
        root = str(_G.get('CUSTOM_FONT_ROOT') or '')
        if not root:
            return
        try:
            q['QtGui'].QDesktopServices.openUrl(q['QtCore'].QUrl.fromLocalFile(root))
        except Exception as exc:
            log('打开字体目录失败', detail=root, exc=exc)

    def files_import():
        importer = getattr(panel, 'import_custom_fonts', None)
        if not callable(importer):
            return
        try:
            importer()
        except Exception as exc:
            log('导入字体失败', exc=exc)
        files_refresh()

    def files_delete():
        item = files_list.currentItem()
        path = str(item.data(Qt.UserRole) or '') if item is not None else ''
        if not path or not os.path.isfile(path):
            return
        if Widgets.QMessageBox.question(
                dlg, '删除字体', '从 LimbusLyric 删除字体文件？\n\n%s' % os.path.basename(path),
                Widgets.QMessageBox.Yes | Widgets.QMessageBox.No,
                Widgets.QMessageBox.No) != Widgets.QMessageBox.Yes:
            return
        try:
            os.remove(path)
            # Deliberately no _reload_custom_application_fonts() here: that helper removes
            # every application font before re-adding, and on this build the re-add can
            # leave the process with no private font at all.  A removed file simply stays
            # registered until the next start, which is harmless.
            if hasattr(panel, '_refresh_font_combo_database'):
                panel._refresh_font_combo_database()
            files_refresh()
            try:
                panel.status.setText('状态：已删除自定义字体 %s' % os.path.basename(path))
            except Exception:
                pass
            log('已删除自定义字体', detail=os.path.basename(path))
        except Exception as exc:
            log('删除自定义字体失败', detail=path, exc=exc)
            Widgets.QMessageBox.warning(dlg, '删除字体失败', str(exc))

    files_buttons = Widgets.QHBoxLayout()
    files_import_btn = Widgets.QPushButton('导入字体')
    files_open_btn = Widgets.QPushButton('打开字体目录')
    files_delete_btn = Widgets.QPushButton('删除选中字体')
    files_reload_btn = Widgets.QPushButton('重新加载字体库')
    files_reload_btn.setToolTip('刚开机时私有字体可能还没进入字体列表；点这里重新加载，命名字体就能正常切换')
    files_buttons.addWidget(files_import_btn)
    files_buttons.addWidget(files_open_btn)
    files_buttons.addWidget(files_delete_btn)
    files_buttons.addWidget(files_reload_btn)
    files_buttons.addStretch()
    files_lay.addLayout(files_buttons)
    def files_reload():
        before = panel.font_combo.currentFont().family() if hasattr(panel, 'font_combo') else ''
        added, total = _register_private_fonts(panel, refresh=False)
        _invalidate_family_index(getattr(panel, 'font_combo', None))
        refresh = getattr(panel, '_refresh_font_combo_database', None)
        if callable(refresh):
            try:
                refresh(before or '')
            except Exception:
                try:
                    refresh()
                except Exception:
                    pass
        files_refresh()
        _refresh_quick_switch(panel)
        named_refresh()
        log('字体库已重新加载', detail='files=%d | registered=%d' % (total, added))
        try:
            panel.status.setText('状态：已重新加载字体库（%d 个字体文件，注册 %d 个）' % (total, added))
        except Exception:
            pass

    files_import_btn.clicked.connect(_safe_slot(files_import))
    files_open_btn.clicked.connect(_safe_slot(files_open_dir))
    files_delete_btn.clicked.connect(_safe_slot(files_delete))
    files_reload_btn.clicked.connect(_safe_slot(files_reload))
    files_refresh()
    tabs.addTab(files_page, '已导入字体文件')

    bottom = Widgets.QHBoxLayout()
    log_btn = Widgets.QPushButton('打开扩展日志')
    log_btn.setToolTip('查看命名字体与同名消歧的运行记录：%s' % log_path())
    close_btn = Widgets.QPushButton('关闭')
    bottom.addWidget(log_btn)
    bottom.addStretch()
    bottom.addWidget(close_btn)
    lay.addLayout(bottom)
    log_btn.clicked.connect(_safe_slot(_open_log))
    close_btn.clicked.connect(dlg.accept)
    dlg.exec_()


# --------------------------------------------------------------------------------------
# UI: quick switch combo next to the existing 管理字体 button
# --------------------------------------------------------------------------------------
def _refresh_quick_switch(panel):
    combo = getattr(panel, '_ext_named_font_combo', None)
    if combo is None:
        return
    try:
        rows = load_named_fonts()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem('一键切换字体' if rows else '一键切换字体 · 暂无', '')
        for rec in rows:
            label = str(rec.get('name') or '')
            if not _family_is_present(panel, rec.get('family')):
                label += '（字体未加载）'
            combo.addItem(label, str(rec.get('name') or ''))
        combo.addItem('管理命名字体…', '__manage__')
        combo.setCurrentIndex(0)
        if rows:
            combo.setToolTip('已保存 %d 个命名字体，选中即刻切换歌词字体；最后一项打开字体管理器'
                             % len(rows))
        else:
            combo.setToolTip('还没有命名字体：点右侧「▾」展开，或点「管理字体」新建')
    except Exception as exc:
        log('刷新一键切换下拉框失败', exc=exc)
    finally:
        try:
            combo.blockSignals(False)
        except Exception:
            pass


def _on_quick_switch(panel, index):
    combo = getattr(panel, '_ext_named_font_combo', None)
    if combo is None or index <= 0:
        return
    data = str(combo.itemData(index) or '')
    try:
        combo.blockSignals(True)
        combo.setCurrentIndex(0)
    except Exception:
        pass
    finally:
        try:
            combo.blockSignals(False)
        except Exception:
            pass
    if data == '__manage__':
        manage_fonts_dialog(panel)
        _refresh_quick_switch(panel)
        return
    for rec in load_named_fonts():
        if str(rec.get('name') or '') == data:
            apply_named_font(panel, rec, source='quick-switch')
            return


def _install_quick_switch(panel):
    if getattr(panel, '_ext_named_font_combo', None) is not None:
        return True
    btn = getattr(panel, 'manage_font_btn', None)
    if btn is None:
        return False
    layout = _layout_containing(btn)
    if layout is None:
        return False
    q = _qt()
    Widgets = q['QtWidgets']
    combo = Widgets.QComboBox()
    combo.setObjectName('extNamedFontQuickSwitch')
    combo.setMinimumWidth(148)
    combo.setMaximumWidth(260)
    panel._ext_named_font_combo = combo
    _refresh_quick_switch(panel)
    # The app theme draws combos without a visible arrow, so follow the app's own
    # idiom (see the preset row) and add a dedicated expand button.
    arrow = Widgets.QPushButton('▾')
    arrow.setObjectName('extNamedFontQuickSwitchArrow')
    arrow.setMaximumWidth(26)
    arrow.setToolTip('展开命名字体列表')
    try:
        arrow.clicked.connect(combo.showPopup)
    except Exception:
        pass
    panel._ext_named_font_arrow = arrow
    if not _insert_widgets_near(btn, [combo, arrow], before=True):
        log('插入一键切换下拉框失败', detail='anchor=manage_font_btn | reason=no-layout')
        panel._ext_named_font_combo = None
        panel._ext_named_font_arrow = None
        return False
    try:
        combo.activated.connect(_safe_slot(lambda i, p=panel: _on_quick_switch(p, i)))
    except Exception:
        try:
            combo.currentIndexChanged.connect(
                _safe_slot(lambda i, p=panel: _on_quick_switch(p, i)))
        except Exception as exc:
            log('绑定一键切换下拉框失败', exc=exc)
    _STATE['quick_switch'] = True
    log('一键切换字体下拉框已安装', detail='position=before-manage-button | expand=arrow-button')
    return True


def _patch_font_ui(control_panel):
    """Wrap __init__ and replace manage_custom_fonts (keeps original behaviour)."""
    original_init = control_panel.__init__
    original_manage = getattr(control_panel, 'manage_custom_fonts', None)

    def _ext_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        _post_init(self)

    control_panel.__init__ = _ext_init

    def _ext_manage(self):
        manage_fonts_dialog(self)

    control_panel.manage_custom_fonts = _ext_manage
    control_panel.manage_custom_fonts._ext_replaces = (
        'ControlPanel.manage_custom_fonts' if callable(original_manage) else 'missing')
    _STATE['font_patch'] = True
    log('字体管理层已安装', detail='named-fonts + one-click-switch | base_manage=%d' % (
        1 if callable(original_manage) else 0))
    return True


# --------------------------------------------------------------------------------------
# lyric identity: same-title disambiguation
# --------------------------------------------------------------------------------------
def _candidate_identity(song, artist, cand_song, cand_artist, siblings):
    """Decide whether one provider row may stand for the requested track.

    Policy: a title match alone is never enough while the player publishes an
    artist credit.  The row must corroborate that credit, or carry no credit at
    all.  Anything else is rejected here and may only come back through the
    widened identity retry, which additionally requires a duration witness.
    """
    if _title_score(song, cand_song) < 0:
        return False, 'title-miss'
    artist = str(artist or '').strip()
    if not _clean(artist):
        # A credit made only of punctuation/symbols carries no identity evidence.
        return True, 'no-artist-wanted'
    if _artist_alias_match(artist, cand_artist):
        return True, 'artist-match'
    if not _clean(cand_artist):
        # A provider row without any credit cannot contradict the player either.
        return True, 'candidate-without-credit'
    return False, 'same-title-other-artist'


def _cache_identity_parts(key):
    """Split the cache key's ``song|artist`` identity slot."""
    try:
        if isinstance(key, (list, tuple)) and len(key) >= 4:
            identity = str(key[3] or '')
            if '|' in identity:
                song, artist = identity.split('|', 1)
                return song, artist
    except Exception:
        pass
    return '', ''


def _title_norm(value):
    """Unicode-aware title key: keeps Cyrillic/Greek/Thai, unlike the CJK-only helper."""
    try:
        text = unicodedata.normalize('NFKC', str(value or '')).casefold()
        return re.sub(r'[\W_]+', '', text, flags=re.UNICODE)
    except Exception:
        return ''


# historical name kept for the cache-purge path
_cache_title_norm = _title_norm


def _cache_entry_conflict(key, value):
    """True when a cached lyric belongs to another release of the same title.

    The cache key carries ``song|artist``; a stored row whose provider metadata names
    a different credited artist (or a different title) was captured before the identity
    gate existed and must never be served again.
    """
    try:
        key_song, key_artist = _cache_identity_parts(key)
        if not key_song and not key_artist:
            return False, ''
        if not isinstance(value, dict):
            return False, ''
        meta = value.get('provider_meta') or {}
        if not isinstance(meta, dict):
            return False, ''
        matched_song = str(meta.get('matched_song') or '')
        matched_artist = str(meta.get('matched_artist') or '')
        if matched_artist and key_artist and not _artist_alias_match(key_artist, matched_artist):
            return True, 'artist:%s->%s' % (key_artist, matched_artist)
        if matched_song and key_song:
            left = _cache_title_norm(key_song)
            right = _cache_title_norm(matched_song)
            # Never judge a script the normalizer cannot represent (Cyrillic, Greek, Thai...).
            if left and right and left != right and left not in right and right not in left:
                return True, 'title:%s->%s' % (key_song, matched_song)
        return False, ''
    except Exception:
        return False, ''


def _cache_row_identity_conflict(row):
    """File-shaped row support: ``{'key': [...], 'value': {...}}``."""
    try:
        if not isinstance(row, dict):
            return False, ''
        return _cache_entry_conflict(row.get('key'), row.get('value') or {})
    except Exception:
        return False, ''


def _purge_identity_conflicts(panel, reason='load'):
    cache = getattr(panel, '_auto_lyric_cache', None)
    if cache is None:
        return 0
    lock = getattr(panel, '_auto_lyric_cache_lock', None)
    removed = []

    def work():
        for key, value in list(cache.items()):
            bad, why = _cache_entry_conflict(key, value)
            if bad:
                cache.pop(key, None)
                removed.append(why)

    try:
        if lock is not None:
            with lock:
                work()
        else:
            work()
    except Exception as exc:
        log('缓存同名冲突清理失败', exc=exc)
        return 0
    if removed:
        try:
            persist = getattr(panel, '_persist_auto_lyric_cache', None)
            if callable(persist):
                persist()
        except Exception:
            pass
        log('缓存同名冲突清理', detail='reason=%s | removed=%d | sample=%s' % (
            reason, len(removed), '; '.join(removed[:3])))
    else:
        log('缓存同名冲突清理', detail='reason=%s | removed=0' % reason)
    return len(removed)


# limbus-splayer-lyric-freshness-v1
def _get_ext_panel():
    return _deref(_EXT_PANEL.get('ref'))


def _evict_auto_lyric_cache_tracks(panel, tracks):
    """Batch startup removals into one snapshot. The host persist method locks again."""
    from contextlib import nullcontext
    try:
        cache = getattr(panel, '_auto_lyric_cache', None)
        if cache is None:
            return 0
        titles, ids = {}, set()
        for title, artist, track_id in tracks:
            name = _clean(str(title or ''))
            if name:
                titles.setdefault(name, set()).add(_clean(str(artist or '')))
            tid = str(track_id or '').strip()
            if tid:
                ids.add(tid)
        if not titles and not ids:
            return 0

        def matches(key, row):
            if isinstance(key, tuple) and len(key) >= 4:
                title, _, artist = str(key[3] or '').partition('|')
                artists = titles.get(title)
                if artists and (not artist or '' in artists or artist in artists or
                                any(_artist_alias_match(a, artist) for a in artists)):
                    return True
            if not ids:
                return False
            if isinstance(key, tuple) and key and str(key[-1] or '').split('_')[0] in ids:
                return True
            meta = row.get('provider_meta') if isinstance(row, dict) else None
            return isinstance(meta, dict) and str(meta.get('netease_song_id') or '').split('_')[0] in ids

        lock = getattr(panel, '_auto_lyric_cache_lock', None)
        with (lock if lock is not None else nullcontext()):
            stale = [key for key, row in cache.items() if matches(key, row)]
            for key in stale:
                cache.pop(key, None)
        if stale:
            persist = getattr(panel, '_persist_auto_lyric_cache', None)
            if callable(persist):
                persist()
            log('SPlayer歌词已清理旧自动缓存', detail='removed=%d' % len(stale))
        return len(stale)
    except Exception as exc:
        log('SPlayer歌词清理旧自动缓存失败', exc=exc)
        return 0


def _evict_auto_lyric_cache_for_track(panel, title='', artist='', track_id=''):
    return _evict_auto_lyric_cache_tracks(panel, [(title, artist, track_id)])


def _evict_saved_ai_lyric_cache(panel):
    if not getattr(panel, '_auto_lyric_cache', None):
        return
    try:
        # The UI's asynchronous snapshot can still be empty during panel construction.
        with open(splayer_ai_lyrics_path(), encoding='utf-8') as stream:
            rows = json.load(stream)
        if not isinstance(rows, list):
            return
        tracks = []
        for row in rows:
            if isinstance(row, dict):
                track = row.get('track') if isinstance(row.get('track'), dict) else {}
                tracks.append((row.get('title') or track.get('title'),
                               row.get('artist') or track.get('artist'), track.get('id')))
        _evict_auto_lyric_cache_tracks(panel, tracks)
    except FileNotFoundError:
        pass
    except Exception as exc:
        log('SPlayer启动清理AI歌词旧缓存失败', exc=exc)


def _patch_splayer_auto_search(panel_cls):
    original = getattr(panel_cls, '_start_auto_search_job', None)
    if not callable(original) or getattr(original, '_ext_splayer_cache_guard', False):
        return

    @functools.wraps(original)
    def start_job(panel, job, *args, **kwargs):
        try:
            if isinstance(job, dict) and _splayer_enabled_fast():
                with _SPLAYER['lock']:
                    bridge = _SPLAYER.get('bridge')
                if bridge is not None and bridge.is_online() and bridge.get_lyrics():
                    state = bridge.get_clock_snapshot() or {}
                    if _splayer_title_match(job.get('song'), state.get('title')):
                        # The host keys the cache by the job identity, even for title aliases.
                        _evict_auto_lyric_cache_for_track(
                            panel, job.get('song'), job.get('artist'), state.get('track_id'))
        except Exception as exc:
            log('SPlayer自动读词缓存检查失败', exc=exc)
        return original(panel, job, *args, **kwargs)

    start_job._ext_splayer_cache_guard = True
    panel_cls._start_auto_search_job = start_job


def _make_cache_loader(original):
    def _load(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        try:
            _evict_saved_ai_lyric_cache(self)
            _purge_identity_conflicts(self, reason='load')
        except Exception as exc:
            log('缓存同名冲突清理异常', exc=exc)
        return result
    return _load


def _make_best(original_best):
    def _ext_best(items, song_name, artist, name_getter, artist_getter):
        rows = list(items or [])
        if not rows:
            return None
        triples = []
        for row in rows:
            try:
                cand_song = name_getter(row)
            except Exception:
                cand_song = ''
            try:
                cand_artist = artist_getter(row)
            except Exception:
                cand_artist = ''
            triples.append((row, cand_song, cand_artist))
        siblings = [(t[1], t[2]) for t in triples]
        acceptable = []
        rejected = []
        for row, cand_song, cand_artist in triples:
            ok, why = _candidate_identity(song_name, artist, cand_song, cand_artist, siblings)
            if ok:
                acceptable.append((row, cand_song, cand_artist, why))
            else:
                rejected.append((cand_song, cand_artist, why))
        if not acceptable:
            if rejected:
                log('同名消歧拒绝', detail='song=%s | artist=%s | candidates=%d | sample=%s' % (
                    song_name, artist, len(rejected),
                    '; '.join('%s/%s(%s)' % (str(x[0])[:24], str(x[1])[:24], x[2])
                              for x in rejected[:3])))
            return None
        score_fn = _G.get('_candidate_score')
        if not callable(score_fn):
            return acceptable[0][0]
        best = acceptable[0]
        best_score = -10 ** 9
        for row, cand_song, cand_artist, why in acceptable:
            try:
                value = int(score_fn(song_name, artist, cand_song, cand_artist))
            except Exception:
                value = 0
            if value > best_score:
                best_score = value
                best = (row, cand_song, cand_artist, why)
        return best[0]
    return _ext_best


def _patch_identity(engine):
    original_best = getattr(engine, '_best', None)
    if not callable(original_best):
        log('同名消歧未安装', detail='LyricSearchEngine._best missing')
        return False
    accepts = _accepts_positional(original_best, 5)
    if accepts is False:
        log('同名消歧未安装', detail=(
            'LyricSearchEngine._best signature incompatible | want=5 positional'))
        return False
    engine._best = staticmethod(_make_best(original_best))
    _STATE['identity_patch'] = True
    log('同名消歧已安装', detail='policy=artist-credit+unique-same-title | fail-closed=1')
    return True


# --------------------------------------------------------------------------------------
# lyric identity: widened identity-first retry (only after the mature chain failed)
# --------------------------------------------------------------------------------------
NETEASE_SEARCH_URL = 'https://music.163.com/api/search/get'
NETEASE_LYRIC_URL = 'https://music.163.com/api/song/lyric'
_NETEASE_SEARCH_BUDGET_SEC = 6.0
_NETEASE_LYRIC_BUDGET_SEC = (2.8, 5.0)
_HTTP_LOCK = threading.Lock()
_HTTP_SESSION = None


def _netease_headers():
    engine = _G.get('LyricSearchEngine')
    headers = getattr(engine, 'HEADERS', None)
    if isinstance(headers, dict) and headers:
        return dict(headers)
    return {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Accept': 'application/json,text/plain,*/*'}


def _http_session():
    """One process-wide ``requests.Session`` so both NetEase probes reuse sockets."""
    global _HTTP_SESSION
    if _HTTP_SESSION is not None:
        return _HTTP_SESSION
    requests = _G.get('requests')
    if requests is None or not hasattr(requests, 'Session'):
        return None
    with _HTTP_LOCK:
        if _HTTP_SESSION is None:
            try:
                session = requests.Session()
                try:
                    session.headers.update(_netease_headers())
                except Exception:
                    pass
                _HTTP_SESSION = session
            except Exception as exc:
                log('网络连接池创建失败', exc=exc)
                _HTTP_SESSION = None
    return _HTTP_SESSION


def _http_get(url, params=None, timeout=None):
    """GET through the shared session, falling back to a plain ``requests.get``."""
    headers = _netease_headers()
    session = _http_session()
    if session is not None:
        try:
            return session.get(url, params=params, headers=headers, timeout=timeout)
        except Exception:
            raise
    requests = _G.get('requests')
    if requests is None:
        return None
    return requests.get(url, params=params, headers=headers, timeout=timeout)


def _request_timeout(budget, deadline):
    """``min(per-request budget, remaining deadline)`` with a small floor."""
    try:
        remaining = float(deadline) - time.monotonic()
    except Exception:
        remaining = float(budget)
    return max(0.3, min(float(budget), remaining))


def _netease_search_rows(keyword, limit=30, timeout=6.0):
    resp = _http_get(NETEASE_SEARCH_URL, params={
        's': str(keyword), 'type': 1, 'limit': int(limit), 'offset': 0,
    }, timeout=timeout)
    if resp is None:
        return []
    resp.raise_for_status()
    payload = resp.json() or {}
    return ((payload.get('result') or {}).get('songs') or [])


def _score_search_row(song, artist, duration_ms, row):
    title = str(row.get('name') or row.get('title') or '')
    title_score = _title_score(song, title)
    if title_score < 0:
        return None
    cand_artist = _artist_text(row)
    artist_ok = bool(_clean(artist)) and _artist_alias_match(artist, cand_artist)
    cand_ms = _as_int(row.get('duration') or row.get('dt') or 0, 0)
    score = title_score
    if artist_ok:
        score += 82
    score += _duration_score(cand_ms, duration_ms)
    return {
        'row': row, 'title': title, 'cand_artist': cand_artist,
        'artist_ok': artist_ok, 'cand_ms': cand_ms,
        'title_score': title_score, 'score': score,
    }


def _pick_identity_row(song, artist, duration_ms, rows):
    scored = []
    for row in list(rows or []):
        if not isinstance(row, dict):
            continue
        info = _score_search_row(song, artist, duration_ms, row)
        if info is not None:
            scored.append(info)
    if not scored:
        return None, 'no-title-candidate'
    # 1. Credit-corroborated candidates always win.
    credit = [x for x in scored if x['artist_ok']]
    if credit:
        best = max(credit, key=lambda x: (x['score'], -abs(x['cand_ms'] - int(duration_ms or 0))))
        return best, 'artist-match'
    if not _clean(artist):
        return max(scored, key=lambda x: x['score']), 'no-artist-wanted'
    # 2. Exact title plus a tight duration witness is strong enough on its own.
    exact = [x for x in scored
             if x['title_score'] >= 170 and _duration_tight(x['cand_ms'], duration_ms)]
    if exact:
        distinct = {_clean(x['cand_artist']) for x in exact if _clean(x['cand_artist'])}
        if len(distinct) <= 1:
            return max(exact, key=lambda x: x['score']), 'duration-witness'
    return None, 'same-title-other-artist'


def _fetch_netease_lyric(song_id, timeout=None):
    resp = _http_get(NETEASE_LYRIC_URL, params={
        'id': int(song_id), 'lv': 1, 'kv': -1, 'tv': -1,
    }, timeout=timeout or _NETEASE_LYRIC_BUDGET_SEC)
    if resp is None:
        return '', ''
    resp.raise_for_status()
    payload = resp.json() or {}
    ordinary = str((payload.get('lrc') or {}).get('lyric') or '')
    translated = str((payload.get('tlyric') or {}).get('lyric') or '')
    return ordinary, translated


FAILOVER_BUDGET_SEC = 3.0
# one provider call may not eat the whole budget; a hung source falls through
PROVIDER_CALL_BUDGET_SEC = 1.6
_FAILOVER_FAIL_CACHE = {}
_FAILOVER_TTL = 90.0
_PROVIDER_FALLBACK = ('网易云', 'QQ音乐', '酷狗')


def _provider_candidates(source):
    """Remaining lyric sources, preferred one excluded."""
    source = str(source or '').strip()
    order = None
    fn = _G.get('_core_provider_order')
    if callable(fn):
        try:
            order = [str(x).strip() for x in fn(source) if str(x or '').strip()]
        except Exception:
            order = None
    if not order:
        order = ([source] if source else []) + [p for p in _PROVIDER_FALLBACK if p != source]
    out = []
    for name in order:
        if name and name != source and name not in out:
            out.append(name)
    return out


def _payload_of(result):
    if isinstance(result, (tuple, list)):
        return str(result[0] or '') if result else ''
    return str(result or '')


def _pair_of(result):
    """Normalize any provider result to the public (lyric, duration) contract."""
    if isinstance(result, (tuple, list)):
        if len(result) >= 3:
            return (result[0], _as_int(result[2], 0))
        if len(result) == 2:
            return (result[0], _as_int(result[1], 0))
        if len(result) == 1:
            return (result[0], 0)
        return (None, 0)
    return (result, 0)


def _engine_cancelled():
    engine = _G.get('LyricSearchEngine')
    try:
        fn = getattr(engine, '_is_cancelled', None)
        return bool(callable(fn) and fn())
    except Exception:
        return False


def _failover_allowed(song, artist, source):
    key = (_clean(song), _clean(artist), str(source or ''))
    now = time.monotonic()
    with _LOCK:
        stamp = _FAILOVER_FAIL_CACHE.get(key)
        return not (stamp is not None and now - stamp < _FAILOVER_TTL)


def _mark_failover_failed(song, artist, source):
    key = (_clean(song), _clean(artist), str(source or ''))
    with _LOCK:
        if len(_FAILOVER_FAIL_CACHE) > 128:
            _FAILOVER_FAIL_CACHE.clear()
        _FAILOVER_FAIL_CACHE[key] = time.monotonic()


def _clear_failover_failed(song, artist, source):
    key = (_clean(song), _clean(artist), str(source or ''))
    with _LOCK:
        _FAILOVER_FAIL_CACHE.pop(key, None)


_R7_CALLER_FRAMES = ('_r7_fast_provider_probe', '_r7_fast_auto_search_impl')


def _racer_caller():
    """True when the empty result came from the R7 multi-provider race.

    That race labels each racer with its own provider, so a racer must never answer
    with another provider's payload.  Every other locked caller only separates
    transport identity from payload provenance (H81), which failover respects.
    """
    try:
        frame = sys._getframe(1)
    except Exception:
        return False
    depth = 0
    while frame is not None and depth < 16:
        try:
            if frame.f_code.co_name in _R7_CALLER_FRAMES:
                return True
        except Exception:
            return False
        frame = frame.f_back
        depth += 1
    return False


def _provider_failover(original_search, song, artist, source, provider_duration_ms, started,
                       locked=False, ordinary_for_translation=False, player_track_id=None,
                       deadline=None):
    """Ask the remaining lyric sources one by one after the preferred one came back empty.

    Each step is a provider-locked, ordinary-LRC query, so one step can never borrow
    from another provider again (no hidden cascade, no duplicated network work).
    ``deadline`` (monotonic) is the shared ``FAILOVER_BUDGET_SEC`` window that also
    bounds the widened identity lookup; every step checks it before spending another
    provider call.
    """
    candidates = _provider_candidates(source)
    if not candidates:
        return None
    if deadline is None:
        deadline = float(started) + FAILOVER_BUDGET_SEC
    tried = []
    for provider in candidates:
        if _engine_cancelled():
            tried.append('%s:cancel' % provider)
            break
        remaining = float(deadline) - time.monotonic()
        if remaining <= 0.05:
            tried.append('%s:budget' % provider)
            log('歌词源回退预算用尽', detail='from=%s | remaining=%s | left=%.2fs' % (
                source, ','.join(candidates[len(tried):]) or 'none', max(0.0, remaining)))
            break
        try:
            alt = original_search(
                song, artist, provider, False,
                provider_track_id=None,
                provider_duration_ms=int(provider_duration_ms or 0),
                prefer_precise=False,
                provider_locked=True,
                require_translation_pair=False)
        except Exception as exc:
            tried.append('%s:error' % provider)
            log('歌词源回退候选异常', detail='from=%s | to=%s | song=%s' % (
                source, provider, song), exc=exc)
            continue
        lyric = _payload_of(alt).strip()
        if not lyric:
            tried.append('%s:empty' % provider)
            log('歌词源回退未命中', detail='from=%s | to=%s | song=%s | artist=%s' % (
                source, provider, song, artist))
            continue
        player_duration = int(provider_duration_ms or 0)
        duration = _as_int(_pair_of(alt)[1], 0) or player_duration
        if locked:
            # A source-locked caller keeps its own transport scale; only words travel.
            duration = player_duration
        mode = 'translation-fallback(ordinary-lrc)' if ordinary_for_translation else 'ordinary-lrc'
        detail = ('from=%s | to=%s | song=%s | artist=%s | chars=%d | duration=%d | '
                  'mode=%s | locked=%d | tried=%s') % (
            source, provider, song, artist, len(lyric), duration, mode,
            1 if locked else 0, ','.join(tried) or 'none')
        # The caller rejects a NetEase result whose netease_song_id differs from the
        # player's track id (ncm_result_matches).  A borrowed payload still describes the
        # player's track - identity was checked by title/artist/duration - so carry the
        # player's id with it, otherwise the words are dropped and the overlay stays empty.
        if player_track_id:
            try:
                engine = _G.get('LyricSearchEngine')
                meta = dict(engine.last_provider_meta() or {}) if engine is not None else {}
                meta['netease_song_id'] = str(player_track_id).strip().split('_')[0]
                meta['lyric_payload_source'] = str(meta.get('source') or '')
                meta.setdefault('identity_layer', EXT_TAG)
                meta['identity_reason'] = str(meta.get('identity_reason') or 'failover')
                meta['borrowed_from'] = str(provider)
                if engine is not None:
                    engine._set_provider_meta(**meta)
            except Exception as exc:
                log('歌词源回退身份戳记失败', exc=exc)
        log('歌词源回退命中', detail=detail)
        try:
            sink = _G.get('write_error_log')
            if callable(sink):
                sink('歌词源回退命中', detail=detail)
        except Exception:
            pass
        return (lyric, duration)
    return None


def _identity_wide_search(song, artist, duration_ms, deadline=None):
    """Identity-first NetEase lookup used only when the normal chain returned nothing.

    Every request shares one total ``deadline`` (``FAILOVER_BUDGET_SEC`` from the
    caller) and each single timeout is ``min(per-request budget, remaining)``, so
    a hung NetEase endpoint can no longer stretch the retry far past the failover
    window the caller already promised.
    """
    song = str(song or '').strip()
    artist = str(artist or '').strip()
    if not song:
        return None
    if deadline is None:
        deadline = time.monotonic() + FAILOVER_BUDGET_SEC
    keywords = []
    if artist:
        keywords.append('%s %s' % (song, artist))
    keywords.append(song)
    best = None
    best_reason = ''
    tried = 0
    for keyword in keywords:
        remaining = float(deadline) - time.monotonic()
        if remaining <= 0.05:
            log('同名消歧扩召回预算用尽', detail='query=%s | rows=%d' % (keyword, tried))
            break
        timeout = _request_timeout(_NETEASE_SEARCH_BUDGET_SEC, deadline)
        try:
            try:
                rows = _netease_search_rows(keyword, limit=30, timeout=timeout)
            except TypeError:
                # older/patched helper without the timeout keyword
                rows = _netease_search_rows(keyword, limit=30)
        except Exception as exc:
            log('同名消歧扩召回搜索失败', detail='query=%s | timeout=%.2fs' % (keyword, timeout),
                exc=exc)
            continue
        tried += len(rows)
        picked, reason = _pick_identity_row(song, artist, duration_ms, rows)
        if picked is not None:
            best, best_reason = picked, reason
            break
    if best is None:
        log('同名消歧扩召回无结果', detail='song=%s | artist=%s | rows=%d' % (song, artist, tried))
        return None
    row = best['row']
    song_id = str(row.get('id') or '').strip()
    if not song_id:
        return None
    remaining = float(deadline) - time.monotonic()
    if remaining <= 0.05:
        log('同名消歧歌词直取预算用尽', detail='song_id=%s' % song_id)
        return None
    # A single tuple timeout of (connect, read) capped by the remaining window.
    budget = _NETEASE_LYRIC_BUDGET_SEC
    lyric_timeout = (max(0.3, min(float(budget[0]), remaining)),
                     max(0.3, min(float(budget[1]), remaining)))
    try:
        try:
            ordinary, translated = _fetch_netease_lyric(song_id, lyric_timeout)
        except TypeError:
            ordinary, translated = _fetch_netease_lyric(song_id)
    except Exception as exc:
        log('同名消歧歌词直取失败', detail='song_id=%s | timeout=%s' % (song_id, lyric_timeout),
            exc=exc)
        return None
    if not ordinary or not re.search(r'\[\d{1,3}:\d{1,2}', ordinary):
        log('同名消歧歌词不可用', detail='song_id=%s | chars=%d' % (song_id, len(ordinary or '')))
        return None
    tlyric = ''
    try:
        converter = _G.get('_translation_to_line_lrc')
        if callable(converter) and translated:
            tlyric = str(converter(translated, ordinary) or '')
    except Exception:
        tlyric = ''
    duration = _as_int(best['cand_ms'], 0)
    engine = _G.get('LyricSearchEngine')
    try:
        if engine is not None and hasattr(engine, '_set_provider_meta'):
            engine._set_provider_meta(
                source='网易云', netease_song_id=song_id, duration_ms=duration,
                matched_song=best['title'], matched_artist=best['cand_artist'],
                identity_layer=EXT_TAG, identity_reason=best_reason)
    except Exception:
        pass
    if tlyric:
        try:
            remember = getattr(engine, '_remember_bilingual_pair', None)
            if callable(remember):
                remember(song, artist, '网易云', duration, ordinary, tlyric)
        except Exception:
            pass
    log('同名消歧扩召回命中', detail=(
        'song=%s | wanted_artist=%s | matched=%s/%s | reason=%s | duration=%d | '
        'expected=%d | song_id=%s | translation=%d') % (
        song, artist, best['title'], best['cand_artist'], best_reason,
        duration, int(duration_ms or 0), song_id, 1 if tlyric else 0))
    # Public contract is (lyric, duration); the translation is handed to the bilingual
    # sidecar through the existing same-source pair cache above.
    return (ordinary, duration)


def _retry_allowed(song, artist):
    """Only failed identity retries are throttled, so a real match is never cached out."""
    key = (_clean(song), _clean(artist))
    now = time.monotonic()
    with _LOCK:
        stamp = _IDENTITY_RETRY_CACHE.get(key)
        return not (stamp is not None and now - stamp < _IDENTITY_RETRY_TTL)


def _mark_retry_failed(song, artist):
    key = (_clean(song), _clean(artist))
    with _LOCK:
        if len(_IDENTITY_RETRY_CACHE) > 128:
            _IDENTITY_RETRY_CACHE.clear()
        _IDENTITY_RETRY_CACHE[key] = time.monotonic()


def _clear_retry_mark(song, artist):
    key = (_clean(song), _clean(artist))
    with _LOCK:
        _IDENTITY_RETRY_CACHE.pop(key, None)


_SEARCH_CALL_KWARGS = ('song_name', 'artist', 'source', 'trans_only',
                       'provider_track_id', 'provider_duration_ms', 'prefer_precise',
                       'provider_locked', 'require_translation_pair')


def _accepts_positional(fn, count):
    """True/False/None when ``fn`` can take ``count`` positional arguments."""
    try:
        sig = inspect.signature(fn)
    except Exception:
        return None
    total = 0
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_POSITIONAL:
            return True
        if param.kind in (inspect.Parameter.POSITIONAL_ONLY,
                          inspect.Parameter.POSITIONAL_OR_KEYWORD):
            total += 1
    return total >= int(count)


def _search_signature_ok(fn):
    """True/False/None: does ``fn`` accept this extension's keyword contract?"""
    try:
        sig = inspect.signature(fn)
    except Exception:
        return None
    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return True
    accepted = {name for name, p in params.items()
                if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD,
                              inspect.Parameter.KEYWORD_ONLY)}
    return all(name in accepted for name in _SEARCH_CALL_KWARGS)


def _call_search_compat(original_search, song_name, artist='', **kwargs):
    """Call the engine search with the full contract, degrade on an old signature.

    Guards against a frozen build whose ``search`` predates one of the keyword
    arguments: rather than raising into the renderer, drop to the historical
    four-positional form once.
    """
    try:
        return original_search(song_name, artist, **kwargs)
    except TypeError as exc:
        message = str(exc)
        if 'unexpected keyword argument' not in message:
            raise
        log('歌词源调用签名回退', detail=message)
        return original_search(song_name, artist, kwargs.get('source', '网易云'),
                               kwargs.get('trans_only', False))


def _make_search(original_search):
    def _ext_search_impl(song_name, artist='', source='网易云', trans_only=False,
                    provider_track_id=None, provider_duration_ms=0,
                    prefer_precise=True, provider_locked=False,
                    require_translation_pair=False):
        started = time.monotonic()
        # SPlayer-Next direct path: only when the bridge is already online and the
        # request is the track SPlayer is actually playing.  A miss is a pure
        # passthrough to the mature provider chain, including its L1 cache.
        try:
            direct_hit = _splayer_search_override(
                song_name, artist, trans_only=trans_only, source=source,
                provider_duration_ms=provider_duration_ms, provider_track_id=provider_track_id)
            if direct_hit is not None:
                setter = getattr(_G.get('LyricSearchEngine'), '_set_provider_meta', None)
                if callable(setter):
                    meta = {'source': source, 'lyric_payload_source': 'SPlayer-Next',
                            'duration_ms': int(direct_hit[1] or 0)}
                    if source == '网易云' and provider_track_id:
                        meta['netease_song_id'] = str(provider_track_id).strip().split('_')[0]
                    setter(**meta)
                log('SPlayer直连歌词命中', detail=(
                    'song=%s | source=%s | trans_only=%d | duration_ms=%d | network=0') % (
                    song_name, source, 1 if trans_only else 0, int(direct_hit[1] or 0)))
                return direct_hit
        except Exception as exc:
            log('SPlayer直连歌词跳过', detail='song=%s | source=%s' % (song_name, source), exc=exc)
        fast_key = _search_key(song_name, artist, source, trans_only, provider_track_id,
                               prefer_precise, provider_locked, require_translation_pair)
        cached = _l1_get(fast_key, provider_duration_ms, restore_meta=True)
        if cached is not None:
            _SPEED['hits'] += 1
            log('歌词源速度', detail='song=%s | source=%s | mode=cache | ms=%d' % (
                song_name, source, int((time.monotonic() - started) * 1000)))
            return cached
        if wait_prefetch(fast_key, 2.5):
            cached = _l1_get(fast_key, provider_duration_ms, restore_meta=True)
            if cached is not None:
                _SPEED['hits'] += 1
                log('歌词源速度', detail='song=%s | source=%s | mode=prefetch | ms=%d' % (
                    song_name, source, int((time.monotonic() - started) * 1000)))
                return cached
        # Mixed sources: ask every provider, compare, follow the user's priority.
        if not (provider_locked and _racer_caller()):
            try:
                if mixed_enabled():
                    mixed_hit = mixed_search(
                        original_search, song_name, artist, source, trans_only,
                        provider_duration_ms, prefer_precise, provider_locked, started,
                        player_track_id=provider_track_id, require_pair=require_translation_pair)
                    if mixed_hit is not None:
                        _log_identity_mismatch(song_name, artist)
                        return mixed_hit
                    log('混合词源未取得歌词', detail='song=%s | source=%s' % (song_name, source))
            except Exception as exc:
                log('混合词源异常', detail='song=%s' % song_name, exc=exc)
        # Translation-only + a fully Chinese title/artist: the song has no meaningful
        # translation to find, so accept its ordinary Chinese LRC directly instead of
        # ending up with "found nothing" (1.10.0).
        if trans_only and _clean(song_name) and _chinese_identity(song_name, artist):
            try:
                direct = original_search(
                    song_name, artist, source=source, trans_only=False,
                    provider_track_id=provider_track_id,
                    provider_duration_ms=provider_duration_ms,
                    prefer_precise=prefer_precise, provider_locked=provider_locked,
                    require_translation_pair=False)
            except Exception as exc:
                direct = None
                log('中文曲普通LRC优先失败', detail='song=%s | source=%s' % (song_name, source),
                    exc=exc)
            direct_pair = _pair_of(direct)
            if str(direct_pair[0] or '').strip():
                log('中文曲普通LRC优先命中', detail=(
                    'song=%s | artist=%s | source=%s | chars=%d | duration=%d | mode=zh-ordinary' % (
                        song_name, artist, source, len(direct_pair[0]),
                        int(direct_pair[1] or 0))))
                return direct_pair
        # Never hold _SEARCH_LOCK across the provider request: the lock exists only
        # for the L1 dictionaries, and wrapping the blocking network call made every
        # other search/prefetch wait for the slowest provider.
        result = _call_search_compat(
            original_search, song_name, artist, source=source, trans_only=trans_only,
            provider_track_id=provider_track_id,
            provider_duration_ms=provider_duration_ms,
            prefer_precise=prefer_precise, provider_locked=provider_locked,
            require_translation_pair=require_translation_pair)
        pair = _pair_of(result)
        if str(pair[0] or '').strip():
            _l1_put(fast_key, pair[0], pair[1])
        with _SEARCH_LOCK:
            _SPEED['cold'] += 1
        log('歌词源速度', detail='song=%s | source=%s | mode=engine | ms=%d' % (
            song_name, source, int((time.monotonic() - started) * 1000)))
        if str(pair[0] or '').strip():
            _log_identity_mismatch(song_name, artist)
            return pair
        if not str(song_name or '').strip():
            return pair
        if _engine_cancelled():
            log('歌词源回退跳过', detail='song=%s | source=%s | reason=cancelled' % (song_name, source))
            return pair
        locked = bool(provider_locked)
        if locked and _racer_caller():
            log('歌词源回退跳过', detail='song=%s | source=%s | reason=r7-racer' % (song_name, source))
            return pair
        # One budget for the whole retry chain: provider failover and the widened
        # identity lookup share it, so a hung NetEase endpoint cannot add seconds
        # after the failover window has already been spent.
        deadline = started + FAILOVER_BUDGET_SEC
        # Translation-only already probes every provider for a translation inside the
        # mature chain.  When none of them carries one, a manual source switch would
        # still show the ordinary lyric, so do exactly that here instead of leaving the
        # overlay empty (1.9.1).
        if trans_only:
            if not _clean(artist):
                log('歌词源回退跳过', detail='song=%s | source=%s | reason=no-artist' % (
                    song_name, source))
                return pair
            if not _failover_allowed(song_name, artist, source):
                log('歌词源回退跳过', detail='song=%s | source=%s | reason=throttled-after-failure' % (
                    song_name, source))
                return pair
            hit = None
            try:
                hit = _provider_failover(
                    original_search, song_name, artist, source,
                    provider_duration_ms, started, locked=locked,
                    ordinary_for_translation=True,
                    player_track_id=provider_track_id, deadline=deadline)
            except Exception as exc:
                hit = None
                log('仅翻译回退异常', detail='song=%s | from=%s' % (song_name, source),
                    exc=exc)
            if hit is not None:
                _clear_failover_failed(song_name, artist, source)
                return hit
            _mark_failover_failed(song_name, artist, source)
            return pair
        if not _clean(artist):
            log('歌词源回退跳过', detail='song=%s | source=%s | reason=no-artist' % (
                song_name, source))
            return pair
        if _failover_allowed(song_name, artist, source):
            hit = None
            try:
                hit = _provider_failover(
                    original_search, song_name, artist, source,
                    provider_duration_ms, started, locked=locked,
                    player_track_id=provider_track_id, deadline=deadline)
            except Exception as exc:
                hit = None
                log('歌词源回退异常', detail='song=%s | from=%s' % (song_name, source), exc=exc)
            if hit is not None:
                _clear_failover_failed(song_name, artist, source)
                return hit
            _mark_failover_failed(song_name, artist, source)
        else:
            log('歌词源回退跳过', detail='song=%s | source=%s | reason=throttled-after-failure' % (
                song_name, source))
        # 2) identity-first widened NetEase lookup as the last resort
        if not locked and _retry_allowed(song_name, artist):
            found = None
            try:
                found = _identity_wide_search(
                    song_name, artist, provider_duration_ms, deadline=deadline)
            except Exception as exc:
                found = None
                log('同名消歧扩召回异常', detail='song=%s | artist=%s' % (song_name, artist),
                    exc=exc)
            if found is not None:
                _clear_retry_mark(song_name, artist)
                return found
            _mark_retry_failed(song_name, artist)
        return pair

    def _ext_search(song_name, artist='', source='网易云', trans_only=False,
                    provider_track_id=None, provider_duration_ms=0,
                    prefer_precise=True, provider_locked=False,
                    require_translation_pair=False):
        result = _ext_search_impl(
            song_name, artist, source=source, trans_only=trans_only,
            provider_track_id=provider_track_id,
            provider_duration_ms=provider_duration_ms,
            prefer_precise=prefer_precise, provider_locked=provider_locked,
            require_translation_pair=require_translation_pair)
        # 1.16.0: remember a native-chain lyric that answered for an SPlayer
        # track with no lyric of its own.  A failure here never affects search.
        try:
            _splayer_capture_fallback(song_name, artist, source, result)
        except Exception as exc:
            log('SPlayer兜底歌词记录异常', detail='song=%s' % song_name, exc=exc)
        return result

    return _ext_search


def _log_identity_mismatch(song, artist):
    try:
        engine = _G.get('LyricSearchEngine')
        meta = engine.last_provider_meta() if engine is not None else {}
    except Exception:
        meta = {}
    if not isinstance(meta, dict):
        return
    matched_song = str(meta.get('matched_song') or '')
    matched_artist = str(meta.get('matched_artist') or '')
    if not matched_song or not matched_artist or not str(artist or '').strip():
        return
    if _artist_alias_match(artist, matched_artist):
        return
    if _title_score(song, matched_song) < 170:
        return
    log('同名消歧提示', detail=(
        'song=%s | wanted_artist=%s | provider=%s | matched_artist=%s | '
        'action=keep(duration/credit gate already passed)') % (
        song, artist, meta.get('source') or '', matched_artist))


def _patch_search(engine):
    original = getattr(engine, 'search', None)
    if not callable(original):
        log('同名消歧扩召回未安装', detail='LyricSearchEngine.search missing')
        return False
    # Probe the callable before replacing it: a build whose search does not accept
    # our keyword contract must keep working untouched instead of failover calling
    # it with unknown keywords.  None means "cannot introspect" - keep the
    # positional fallback in _call_search_compat as the safety net.
    accepted = _search_signature_ok(original)
    if accepted is False:
        log('同名消歧扩召回未安装', detail=(
            'LyricSearchEngine.search signature incompatible | need=%s'
            % ','.join(_SEARCH_CALL_KWARGS)))
        return False
    if accepted is None:
        log('同名消歧扩召回签名未知', detail='fallback=positional-4')
    engine.search = staticmethod(_make_search(original))
    _G['_EXT_ORIGINAL_SEARCH'] = original
    _STATE['search_patch'] = True
    log('同名消歧扩召回已安装', detail='provider=netease | limit=30 | trigger=primary-empty-only')
    return True




# --------------------------------------------------------------------------------------
# random scope: bounded or fully random per-song colour / font
# --------------------------------------------------------------------------------------
RANDOM_COLOR_SCOPES = (
    ('safe', '安全调色板（现状）'),
    ('full', '完全随机（全色域）'),
    ('hue', '同色系（围绕当前主色）'),
    ('warm', '暖色系'),
    ('cool', '冷色系'),
    ('muted', '低饱和 / 莫兰迪'),
    ('vivid', '高饱和 / 霓虹'),
    ('custom', '自定义区间…'),
)
RANDOM_FONT_SCOPES = (
    ('safe', '安全随机（现状：可读且覆盖歌词）'),
    ('full', '完全随机（全部已装字体）'),
    ('named', '命名字体库里随机一套'),
    ('picked', '只在我勾选的字体里随机'),
)
_COLOR_DENY_SUBSTRINGS = ('mdl2', 'fluent icons', 'webdings', 'wingdings', 'marlett',
                          'bookshelf symbol', 'emoji', 'symbol')


def ext_settings_path():
    return os.path.join(_config_root(), 'ext_settings.json')


_SETTINGS_LOCK = threading.RLock()
_SETTINGS_STAT_INTERVAL = 1.0
_SETTINGS_CACHE = {'path': None, 'stamp': None, 'data': None,
                   'checked_at': -1e9, 'generation': 0}


def _settings_file_stamp(path=None):
    """``(mtime_ns, size)`` of the settings file, or None when it is absent."""
    try:
        st = os.stat(path or ext_settings_path())
        return (int(st.st_mtime_ns), int(st.st_size))
    except Exception:
        return None


def _settings_generation():
    with _SETTINGS_LOCK:
        return int(_SETTINGS_CACHE.get('generation') or 0)


def _load_raw_settings(peek=False, force=False):
    """Cached raw ``ext_settings.json`` mapping, ``stat`` throttled to 1 second.

    ``peek=True`` never touches the disk while a cache is warm; the taskbar hot
    path uses it.  Every writer refreshes the cache synchronously, so a stale
    value is only possible for a write done by another process, which is what
    the 1 s stat throttle covers anyway.
    """
    path = ext_settings_path()
    now = time.monotonic()
    with _SETTINGS_LOCK:
        cached = _SETTINGS_CACHE.get('data')
        same_path = _SETTINGS_CACHE.get('path') == path
        if cached is not None and same_path:
            if peek:
                return cached
            if (not force
                    and now - float(_SETTINGS_CACHE.get('checked_at') or 0.0)
                    < _SETTINGS_STAT_INTERVAL):
                return cached
        stamp = _settings_file_stamp(path)
        if not force and cached is not None and same_path and stamp == _SETTINGS_CACHE.get('stamp'):
            _SETTINGS_CACHE['checked_at'] = now
            return cached
        # A display fallback must never become the base for a destructive save.
        try:
            with open(path, 'r', encoding='utf-8-sig') as stream:
                data = json.load(stream)
            if not isinstance(data, dict):
                raise ValueError('扩展配置必须为 JSON 对象')
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError, RecursionError) as exc:
            if force:
                log('扩展配置读取失败，已保留原文件', exc=exc)
                raise
            return cached if cached is not None and same_path else {}
        _SETTINGS_CACHE['path'] = path
        _SETTINGS_CACHE['data'] = data
        _SETTINGS_CACHE['stamp'] = stamp
        _SETTINGS_CACHE['checked_at'] = now
        _SETTINGS_CACHE['generation'] = int(_SETTINGS_CACHE.get('generation') or 0) + 1
        return data


def _refresh_settings_cache(path, data):
    """Publish a just-written document immediately (no stat window)."""
    with _SETTINGS_LOCK:
        _SETTINGS_CACHE['path'] = path
        _SETTINGS_CACHE['data'] = data
        _SETTINGS_CACHE['stamp'] = _settings_file_stamp(path)
        _SETTINGS_CACHE['checked_at'] = time.monotonic()
        _SETTINGS_CACHE['generation'] = int(_SETTINGS_CACHE.get('generation') or 0) + 1


def _invalidate_settings_cache():
    with _SETTINGS_LOCK:
        _SETTINGS_CACHE['data'] = None
        _SETTINGS_CACHE['stamp'] = None
        _SETTINGS_CACHE['checked_at'] = -1e9
        _SETTINGS_CACHE['generation'] = int(_SETTINGS_CACHE.get('generation') or 0) + 1


def _deep_merge(base, patch):
    """Recursive merge that keeps every key the caller did not mention.

    ``save_ext_settings`` used to replace the whole document, so a dialog that
    only knew about ``random_color``/``random_font`` silently erased line-size,
    and mixed-source sections.  Sections the patch omits now survive.
    """
    if not isinstance(base, dict) or not isinstance(patch, dict):
        return copy.deepcopy(patch)
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if key in out and isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _default_random_color_cfg():
    return {
        'scope': 'safe', 'hue_base': 210, 'hue_span': 20,
        'custom_hue': [0, 359], 'custom_sat': [10, 100], 'custom_val': [55, 100],
        'strict_full': False,
    }


def _default_random_font_cfg():
    return {'scope': 'safe', 'families': []}


def _default_show_vocalizations_cfg():
    """Vocalizations are shown by default; the user may switch them off anytime."""
    return {'enabled': True}


def _vocalizations_as_bool(value, default=True):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value or '').strip().lower()
    if text in ('1', 'true', 'yes', 'on', 'enabled', '启用', '开启'):
        return True
    if text in ('0', 'false', 'no', 'off', 'disabled', '关闭'):
        return False
    return bool(default)


def _vocalizations_enabled_from(value):
    """Read ``enabled`` from a settings subsection (or a bare boolean)."""
    if isinstance(value, dict):
        return _vocalizations_as_bool(value.get('enabled'), True)
    if value is None:
        return True
    return _vocalizations_as_bool(value, True)


# --------------------------------------------------------------------------------------
# 高潮起伏加大 + 颤抖 (1.17.0)
#
# The tracker is deliberately pure Python and allocation-free on its hot path: the
# renderer calls it every shake tick, and unit tests can drive it with an explicit
# ``now_mono`` without a Qt application or a real audio session.
# --------------------------------------------------------------------------------------
CLIMAX_FX_PRESETS = {
    'soft': {'scale_boost': 0.18, 'shake_amp': 2.5, 'shake_speed': 0.6,
             'gate_peak': 0.26},
    'standard': {'scale_boost': 0.30, 'shake_amp': 5.0, 'shake_speed': 1.2,
                 'gate_peak': 0.22},
    'intense': {'scale_boost': 0.45, 'shake_amp': 8.0, 'shake_speed': 2.0,
                'gate_peak': 0.18},
}
CLIMAX_FX_PRESET_LABELS = {'soft': '柔和', 'standard': '标准', 'intense': '激昂'}
CLIMAX_FX_PRESET_ORDER = ('soft', 'standard', 'intense')
CLIMAX_FX_TARGET_PROCESS = 'SPlayer-Next.exe'
_CLIMAX_FX_CFG = {'stamp': None, 'value': None}
_CLIMAX_FX_UI = {'panel': None}


def _default_climax_fx_cfg():
    """Default section: the feature is enabled, with the standard preset."""
    return {'enabled': True, 'preset': 'standard'}


def _climax_fx_bool(value, default=True):
    return _vocalizations_as_bool(value, default)


def _climax_fx_preset_key(value):
    """Return a valid preset key; unknown/empty values fall back to standard."""
    text = str(value or '').strip().lower()
    if text in CLIMAX_FX_PRESETS:
        return text
    for key, label in CLIMAX_FX_PRESET_LABELS.items():
        if text == str(label).strip().lower():
            return key
    return 'standard'


def _climax_fx_coerce_cfg(section):
    """Normalize one ``climax_fx`` settings section; never raises."""
    out = _default_climax_fx_cfg()
    if isinstance(section, dict):
        if 'enabled' in section:
            out['enabled'] = _climax_fx_bool(section.get('enabled'), True)
        if 'preset' in section:
            out['preset'] = _climax_fx_preset_key(section.get('preset'))
    return out


def _climax_fx_preset_params(preset):
    """Return the parameter table for a preset key (or a preset-like dict)."""
    if isinstance(preset, dict):
        direct = True
        for key in ('scale_boost', 'shake_amp', 'shake_speed', 'gate_peak'):
            if key not in preset:
                direct = False
                break
        if direct:
            return preset
        preset = preset.get('preset') or preset.get('name')
    return CLIMAX_FX_PRESETS[_climax_fx_preset_key(preset)]


def _climax_float(value, default=0.0):
    """Finite float conversion that never raises (NaN/inf use ``default``)."""
    try:
        number = float(value)
    except Exception:
        return float(default)
    try:
        if not math.isfinite(number):
            return float(default)
    except Exception:
        return float(default)
    return number


class ClimaxEnergyTracker(object):
    """Short-surge vs slow-baseline energy tracker for chorus/climax detection.

    ``_fast`` follows the quick peak envelope (fast attack, smooth release),
    ``_slow`` follows a six-second local baseline, and ``_energy`` is the smoothed
    0..1 climax estimate consumed by the renderer.  All state is plain floats so
    the hot path allocates nothing and a unit test can drive it with explicit
    ``now_mono`` values.
    """

    def __init__(self, attack=0.10, release=0.45, slow_tau=6.0):
        self._attack = max(1.0e-3, _climax_float(attack, 0.10))
        self._release = max(1.0e-3, _climax_float(release, 0.45))
        self._slow_tau = max(1.0e-3, _climax_float(slow_tau, 6.0))
        self._fast = 0.0
        self._slow = 0.0
        self._energy = 0.0
        self._last_mono = None

    def update(self, snap, now_mono=None, preset='standard'):
        """Read one ``audio_emphasis_monitor.snapshot()`` and return 0..1 energy."""
        try:
            return self._update(snap, now_mono, preset)
        except Exception:
            # A malformed snapshot must never disturb the renderer.
            try:
                self._energy = 0.0
            except Exception:
                pass
            return 0.0

    def _update(self, snap, now_mono, preset):
        if now_mono is None:
            now = time.monotonic()
        else:
            try:
                now = float(now_mono)
                if not math.isfinite(now):
                    raise ValueError('non-finite now_mono')
            except Exception:
                now = time.monotonic()
        last = self._last_mono
        if last is None or now < last:
            # First tick (or a wall-clock jump backwards): use one nominal frame
            # instead of an unbounded jump so the envelope starts smoothly.
            dt = 1.0 / 60.0
        else:
            dt = now - last
        if not math.isfinite(dt) or dt < 0.0:
            dt = 0.0
        self._last_mono = now

        peak = impact = baseline = 0.0
        try:
            if isinstance(snap, dict):
                peak = _climax_float(snap.get('peak'), 0.0)
                impact = _climax_float(snap.get('impact'), 0.0)
                baseline = _climax_float(snap.get('baseline'), 0.0)
            else:
                getter = getattr(snap, 'get', None)
                if callable(getter):
                    peak = _climax_float(getter('peak'), 0.0)
                    impact = _climax_float(getter('impact'), 0.0)
                    baseline = _climax_float(getter('baseline'), 0.0)
        except Exception:
            peak = impact = baseline = 0.0
        peak = max(0.0, min(1.0, peak))
        impact = max(0.0, min(1.0, impact))
        baseline = max(0.0, min(1.0, baseline))

        release_alpha = 1.0 - math.exp(-dt / self._release)
        slow_alpha = 1.0 - math.exp(-dt / self._slow_tau)
        if peak < 0.03:
            # Silence, pause or a dead session: drop the climax immediately.
            self._fast += (peak - self._fast) * release_alpha
            self._slow += (peak - self._slow) * slow_alpha
            self._energy = 0.0
            return 0.0

        if peak >= self._fast:
            alpha = 1.0 - math.exp(-dt / self._attack)
        else:
            alpha = release_alpha
        self._fast += (peak - self._fast) * alpha
        self._slow += (peak - self._slow) * slow_alpha

        params = _climax_fx_preset_params(preset)
        gate_peak = _climax_float(params.get('gate_peak'), 0.22)
        surge = max(0.0, self._fast - max(self._slow, baseline) * 1.12)
        loud = max(0.0, peak - gate_peak)
        surge_norm = min(1.0, surge / 0.30)
        loud_span = max(0.10, 1.0 - gate_peak)
        loud_norm = min(1.0, loud / loud_span)
        target = 0.58 * surge_norm + 0.42 * loud_norm
        target = max(target, impact * 0.75)
        target = max(0.0, min(1.0, target))

        if target > self._energy:
            alpha = 1.0 - math.exp(-dt / 0.10)
        else:
            alpha = 1.0 - math.exp(-dt / 0.35)
        self._energy += (target - self._energy) * alpha
        if self._energy < 0.001:
            self._energy = 0.0
        self._energy = max(0.0, min(1.0, self._energy))
        return float(self._energy)

    def current_energy(self):
        try:
            return max(0.0, min(1.0, float(self._energy)))
        except Exception:
            return 0.0

    def reset(self):
        self._fast = 0.0
        self._slow = 0.0
        self._energy = 0.0
        self._last_mono = None


def climax_fx_cfg():
    """Public accessor for the ``climax_fx`` settings section (cached per write)."""
    stamp = _settings_generation()
    if _CLIMAX_FX_CFG['value'] is not None and _CLIMAX_FX_CFG['stamp'] == stamp:
        return _CLIMAX_FX_CFG['value']
    try:
        raw = load_ext_settings().get('climax_fx')
        cfg = _climax_fx_coerce_cfg(raw)
    except Exception:
        cfg = _default_climax_fx_cfg()
    _CLIMAX_FX_CFG['stamp'] = stamp
    _CLIMAX_FX_CFG['value'] = cfg
    return cfg


def climax_fx_enabled():
    """Cheap hot-path 高潮加大颤抖 switch."""
    try:
        return bool(climax_fx_cfg().get('enabled', True))
    except Exception:
        return True


def climax_fx_status():
    """Public diagnostic status for the 高潮加大颤抖 layer."""
    try:
        cfg = climax_fx_cfg()
    except Exception:
        cfg = _default_climax_fx_cfg()
    key = _climax_fx_preset_key(cfg.get('preset'))
    return {
        'enabled': bool(cfg.get('enabled', True)),
        'preset': key,
        'label': CLIMAX_FX_PRESET_LABELS.get(key, key),
        'params': dict(CLIMAX_FX_PRESETS.get(key) or {}),
        'patch': bool(_STATE.get('climax_patch')),
        'ui': bool(_STATE.get('climax_ui')),
    }


def _set_vocalizations_cache(value, loaded=True):
    enabled = _vocalizations_enabled_from(value)
    with _SETTINGS_LOCK:
        _SHOW_VOCALIZATIONS['enabled'] = bool(enabled)
        _SHOW_VOCALIZATIONS['loaded'] = bool(loaded)
    return bool(enabled)


def show_vocalizations_enabled():
    """Return the live "显示语气词/和声" switch from the in-memory cache.

    The renderer's ``parse_lrc`` hook is on the hot path, so this function never
    stats or reads ``ext_settings.json``.  The cache is primed once by
    :func:`install` / :func:`load_ext_settings` and then updated synchronously by
    :func:`save_ext_settings` (the checkbox uses the same path).
    """
    if not _SHOW_VOCALIZATIONS.get('loaded'):
        # One-time prime only; every later call is pure memory.
        try:
            load_ext_settings(peek=True)
        except Exception:
            _SHOW_VOCALIZATIONS['loaded'] = True
    return bool(_SHOW_VOCALIZATIONS.get('enabled', True))


def load_ext_settings(peek=False):
    with _SETTINGS_LOCK:
        data = copy.deepcopy(_load_raw_settings(peek=peek))
        vocal = data.get('show_vocalizations') if isinstance(data, dict) else None
        merged_vocal = _default_show_vocalizations_cfg()
        merged_vocal['enabled'] = _vocalizations_enabled_from(vocal)
        _set_vocalizations_cache(merged_vocal)
    if not isinstance(data, dict):
        data = {}
    color = data.get('random_color') if isinstance(data.get('random_color'), dict) else {}
    font = data.get('random_font') if isinstance(data.get('random_font'), dict) else {}
    merged_color = _default_random_color_cfg()
    merged_color.update({k: v for k, v in color.items() if k in merged_color})
    merged_font = _default_random_font_cfg()
    merged_font.update({k: v for k, v in font.items() if k in merged_font})
    size = data.get('line_size') if isinstance(data.get('line_size'), dict) else {}
    merged_size = _default_line_size_cfg()
    merged_size.update({k: v for k, v in size.items() if k in merged_size})
    if not isinstance(merged_size.get('tracks'), dict):
        merged_size['tracks'] = {}
    char = data.get('char_size') if isinstance(data.get('char_size'), dict) else {}
    merged_char = _default_char_size_cfg()
    merged_char.update({k: v for k, v in char.items() if k in merged_char})
    if merged_char.get('scope') not in ('relative', 'absolute') or ('scope' not in char and char.get('enabled') is True):
        merged_char['scope'] = 'absolute' if char.get('enabled') is True else 'relative'
    merged_char['delta_pct'] = max(5, min(80, _as_int(merged_char.get('delta_pct'), 25)))
    mixed = data.get('mixed_source') if isinstance(data.get('mixed_source'), dict) else {}
    merged_mixed = {'enabled': False, 'priority': ['网易云', 'QQ音乐', '酷狗']}
    for key in list(merged_mixed):
        if key in mixed:
            merged_mixed[key] = mixed[key]
    splayer = data.get('splayer_direct') if isinstance(data.get('splayer_direct'), dict) else {}
    merged_splayer = _splayer_coerce_cfg(splayer)
    climax = data.get('climax_fx')
    merged_climax = _climax_fx_coerce_cfg(climax)
    if merged_color.get('scope') not in dict(RANDOM_COLOR_SCOPES):
        merged_color['scope'] = 'safe'
    if merged_font.get('scope') not in dict(RANDOM_FONT_SCOPES):
        merged_font['scope'] = 'safe'
    families = merged_font.get('families')
    merged_font['families'] = [str(x) for x in families if str(x).strip()] \
        if isinstance(families, list) else []
    return {'schema': 1, 'random_color': merged_color, 'random_font': merged_font,
            'line_size': merged_size, 'char_size': merged_char,
            'min_line_stay': _min_line_stay_options(data.get('min_line_stay')),
            'default_cover_dismissed': data.get('default_cover_dismissed') is True,
            'mixed_source': merged_mixed,
            'screenshot_auto_hide': _screenshot_options(data.get('screenshot_auto_hide')),
            'splayer_direct': merged_splayer, 'show_vocalizations': merged_vocal,
            'climax_fx': merged_climax, 'screen_guard': _screen_guard_options(data.get('screen_guard'))}


def save_ext_settings(payload, *, typography_tracks=None):
    """Deep-merge ``payload`` into the existing document, then write atomically."""
    path = ext_settings_path()
    patch = payload if isinstance(payload, dict) else {}
    with _SETTINGS_LOCK:
        base = _load_raw_settings(force=True)
        merged = _deep_merge(base, patch)
        if 'screenshot_auto_hide' in patch:
            merged['screenshot_auto_hide'] = _screenshot_options(merged.get('screenshot_auto_hide'))
        merged.pop('taskbar_lyric', None)
        if typography_tracks is not None:
            keys, rows = typography_tracks
            line = merged.setdefault('line_size', {})
            tracks = line.get('tracks')
            tracks = tracks if isinstance(tracks, dict) else {}
            for key in keys:
                tracks.pop(key, None)
            if keys and rows:
                tracks[keys[0]] = dict(rows)
            line['tracks'] = tracks
        merged.setdefault('schema', 1)
        try:
            _write_json_atomic(path, merged)
        except Exception:
            # The file on disk is unknown now: let the next read re-stat it.
            _invalidate_settings_cache()
            raise
        _refresh_settings_cache(path, copy.deepcopy(merged))
        if 'show_vocalizations' in patch or 'show_vocalizations' in merged:
            try:
                _set_vocalizations_cache(merged.get('show_vocalizations'))
            except Exception:
                pass
    return merged


def _settings_save_failed(panel, label, exc, dialog=None):
    log(label + '保存失败', exc=exc)
    message = label + '未保存，请检查 ext_settings.json 的格式和写入权限。'
    try:
        if dialog is None:
            panel.status.setText('状态：' + message)
            return
    except Exception:
        pass
    try:
        _qt()['QtWidgets'].QMessageBox.warning(dialog or panel, '保存失败', message)
    except Exception:
        pass


def _save_ui_settings(panel, label, changes, *, dialog=None, typography_tracks=None):
    try:
        save_ext_settings(changes, typography_tracks=typography_tracks)
        return True
    except Exception as exc:
        _settings_save_failed(panel, label, exc, dialog)
        return False


# --------------------------------------------------------------------------------------
# 显示语气词/和声 (1.15.2)
#
# The host parser is intentionally not rewritten.  Two lossless host behaviours
# still erase a backing vocal that shares its lead line's start time:
#
#   * ``by_time[at_ms] = (body, precise)`` overwrites an identical timestamp, and
#   * the final pass merges any event less than 80 ms after its predecessor.
#
# When the switch is on we gently nudge *only* the later line's leading LRC
# timestamps so the untouched host ``parse_lrc`` can keep both rows.  Text,
# inline Enhanced-LRC/YRC word clocks, metadata, diagnostics and every return
# shape stay exactly as the host produced them.
# --------------------------------------------------------------------------------------
_VOCAL_MIN_GAP_MS = 85
_VOCAL_LRC_TIME_RE = re.compile(
    r'\[\s*(\d{1,3})\s*:\s*(\d{1,2})'
    r'(?:(?:\.(\d{1,3}))|(?::(\d{1,3})))?\s*\]')
_VOCAL_LRC_METADATA_RE = re.compile(
    r'^\s*\[\s*(?:ti|ar|al|by|offset|kana|re|ve|length|id|hash|sign|language|'
    r'tool|encoding)\s*:', re.I)
_VOCAL_CREDIT_RE = re.compile(
    r'^(?:'
    r'词|詞|曲|编曲|編曲|作词|作詞|作曲|歌詞|歌词|'
    r'演唱|歌手|制作|製作|制作人|监制|監製|統籌|统筹|'
    r'混音|母带|母帶|录音|錄音|和声|和聲|'
    r'吉他|貝斯|贝斯|鼓|键盘|鍵盤|弦乐|弦樂|'
    r'lyrics?|lyricist|composer|arranged|arranger|producer|produced|'
    r'vocal|vocals|music|words|op|sp|发行|發行|出品|'
    r'composed|written|performed|mixed|mastered|recorded|'
    r'animation|illustration|movie|video'
    r')\s*(?:[:：]|by\b)', re.I)


def _vocal_fraction_ms(value):
    if value is None or value == '':
        return 0
    digits = str(value)
    if len(digits) == 1:
        return int(digits) * 100
    if len(digits) == 2:
        return int(digits) * 10
    return int(digits[:3])


def _vocal_match_ms(match):
    minute = int(match.group(1))
    second = int(match.group(2))
    if second >= 60:
        return None
    fraction = match.group(3) if match.group(3) is not None else match.group(4)
    return (minute * 60 + second) * 1000 + _vocal_fraction_ms(fraction)


def _vocal_line_timestamps(line):
    """Return ``(times_ms, spans, body)`` for consecutive leading LRC tags."""
    raw = str(line or '')
    pos = 1 if raw.startswith('\ufeff') else 0
    times, spans = [], []
    length = len(raw)
    while pos < length:
        match = _VOCAL_LRC_TIME_RE.match(raw, pos)
        if match is None:
            space = re.match(r'[ \t]+', raw[pos:])
            if space is not None:
                pos += space.end()
                continue
            break
        ms = _vocal_match_ms(match)
        if ms is None:
            break
        times.append(ms)
        spans.append((match.start(), match.end(), ms, match))
        pos = match.end()
    return times, spans, raw[pos:].strip()


def _vocal_format_timestamp(ms, match):
    """Rewrite one tag as millisecond precision, keeping its ``.``/``:`` style."""
    ms = max(0, int(ms))
    minute, rem = divmod(ms, 60000)
    second, milli = divmod(rem, 1000)
    separator = ':' if match.group(4) is not None else '.'
    return '[%02d:%02d%s%03d]' % (minute, second, separator, milli)


def _vocal_rewrite_line(raw, spans, delta):
    pieces, last = [], 0
    for start, end, ms, match in spans:
        pieces.append(raw[last:start])
        pieces.append(_vocal_format_timestamp(ms + delta, match))
        last = end
    pieces.append(raw[last:])
    return ''.join(pieces)


def _vocal_is_production_credit(text):
    body = str(text or '').strip()
    if not body:
        return False
    return bool(_VOCAL_CREDIT_RE.match(body))


def _expand_vocalization_lines(lrc_text):
    """Nudge colliding backing-vocal lines apart before the host parser sees them.

    Every non-colliding line (and its exact newline terminator) is copied
    verbatim.  Only the later line of a same-timestamp / sub-85 ms pair gets a
    small positive delta on its leading timestamps; inline word clocks and text
    are untouched.
    """
    if not isinstance(lrc_text, str) or not lrc_text:
        return lrc_text
    parts = re.split(r'(\r\n|\n|\r)', lrc_text)
    out = []
    previous = None
    for part in parts:
        if not part or part in ('\n', '\r\n', '\r'):
            out.append(part)
            continue
        stripped = part.strip('\ufeff').strip()
        if not stripped:
            out.append(part)
            previous = None
            continue
        if _VOCAL_LRC_METADATA_RE.match(stripped):
            # Metadata does not interrupt sung-line adjacency.
            out.append(part)
            continue
        times, spans, body = _vocal_line_timestamps(part)
        if not times:
            out.append(part)
            previous = None
            continue
        start = int(times[0])
        if previous is not None and body and previous['body']:
            gap = start - previous['start']
            if (-_VOCAL_MIN_GAP_MS < gap < _VOCAL_MIN_GAP_MS
                    and body != previous['body']
                    and not _vocal_is_production_credit(body)):
                delta = previous['start'] + _VOCAL_MIN_GAP_MS - start
                if delta > 0:
                    part = _vocal_rewrite_line(part, spans, delta)
                    start += delta
        out.append(part)
        previous = {'start': start, 'body': body} if body else None
    return ''.join(out)


try:
    from limbus_core.local_lyrics import (
        complete_duet_text as _complete_duet_text,
        preserve_duet_lrc as _preserve_duet_lrc,
    )
except ImportError:
    # Allow the extension to load alongside older hosts without the core module.
    def _complete_duet_text(word_text, full_text):
        return ""

    def _preserve_duet_lrc(text):
        return text


def _patch_vocalizations_parser(module_globals):
    """Wrap the host ``parse_lrc`` so it preserves 语气词/和声 when enabled."""
    g = module_globals if isinstance(module_globals, dict) else {}
    original = g.get('parse_lrc')
    if not callable(original):
        log('语气词/和声解析器未安装', detail='parse_lrc missing')
        return False
    if getattr(original, '_h96_vocalizations', False):
        _STATE['vocalizations_parser'] = True
        return True
    try:
        parameters = inspect.signature(original).parameters
        accepts_diagnostics = (
            'diagnostics' in parameters
            or any(param.kind == inspect.Parameter.VAR_KEYWORD
                   for param in parameters.values()))
    except Exception:
        accepts_diagnostics = True

    @functools.wraps(original)
    def _ext_parse_lrc(lrc_text, diagnostics=True, *args, **kwargs):
        text = _preserve_duet_lrc(lrc_text)
        if show_vocalizations_enabled():
            try:
                text = _expand_vocalization_lines(text)
            except Exception as exc:
                log('语气词/和声预处理失败，按原文解析', exc=exc)
        if accepts_diagnostics:
            return original(text, *args, diagnostics=diagnostics, **kwargs)
        return original(text, *args, **kwargs)

    try:
        _ext_parse_lrc._h96_vocalizations = True
        _ext_parse_lrc._limbus_layer = EXT_TAG
    except Exception:
        pass
    try:
        g['parse_lrc'] = _ext_parse_lrc
    except Exception as exc:
        log('语气词/和声解析器安装失败', exc=exc)
        return False
    _STATE['vocalizations_parser'] = True
    log('语气词/和声解析器已安装', detail='hook=parse_lrc | min_gap=%dms' % _VOCAL_MIN_GAP_MS)
    return True


# --------------------------------------------------------------------------------------
# SPlayer-Next direct bridge (1.15.0)
#
# SPlayer-Next exposes a tiny unauthenticated localhost HTTP API.  The bridge is a
# deliberately separate, lazy clock/lyric source:
#
#   * no Qt object is ever touched from its daemon thread;
#   * its own requests.Session is used with a hard (0.25, 0.5) timeout;
#   * offline probing is slow (2 s), playing polling is fast (250 ms) and paused
#     polling is gentle (1 s);
#   * three consecutive failures demote it immediately, so the normal GSMTC path
#     takes over without the user doing anything.
#
# The public surface intentionally mirrors LimbusLyric's MediaSessionSync state
# dictionary, and the lyric text is emitted as the same YRC shape NetEase uses.
# --------------------------------------------------------------------------------------
SPLAYER_DEFAULT_HOST = '127.0.0.1'
SPLAYER_DEFAULT_PORT = 14558
SPLAYER_BRIDGE_DEFAULT_PORT = 14568
# 1.18.0: SPlayer-Next is registered as a native entry of the prompt's player
# combo.  The profile stays additive: the GSMTC pipeline keeps its own sources,
# and this entry only feeds the player selector / process matching.
SPLAYER_PLAYER_NAME = 'SPlayer-Next'
SPLAYER_PLAYER_SPEC = {'process': 'SPlayer-Next.exe', 'pattern': r'^(.+)\s*-\s*(.+?)$'}
_SPLAYER_STATUS_RETRY_SEC = 30.0
_SPLAYER_TIMEOUT = (0.25, 0.5)
_SPLAYER_OFFLINE_INTERVAL = 2.0
_SPLAYER_PLAYING_INTERVAL = 0.25
_SPLAYER_PAUSED_INTERVAL = 1.0
_SPLAYER_MAX_FAILURES = 3
_SPLAYER_DISCOVER_TTL = 5.0
_SPLAYER = {
    'bridge': None,
    'lock': threading.RLock(),
    'enabled': None,
    'cfg_at': -1e9,
    'takeover_active': False,
    'last_error': '',
}
_SPLAYER_DISCOVER = {'at': -1e9, 'port': None}
_SPLAYER_LOG = {'online': False, 'lyric': '', 'transport': 0.0}
# 1.16.0: the one lyric the provider chain found for an SPlayer track that has no
# lyric of its own.  The panel offers it for an explicit, user-confirmed writeback.
_SPLAYER_FALLBACK = {'lock': threading.RLock(), 'record': None}
_SPLAYER_FALLBACK_RETRY_SEC = 15.0
_SPLAYER_YRC_LINE_RE = re.compile(r'^\s*\[\s*(\d+)\s*,\s*(\d+)\s*\](.*)$')
_SPLAYER_YRC_WORD_RE = re.compile(
    r'\(\s*(\d+)\s*,\s*(\d+)\s*,\s*\d+\s*\)(.*?)'
    r'(?=\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\)|$)')
# Enhanced-LRC inline word clock: ``<mm:ss.xxx>`` (also ``<mm:ss>`` / ``<mm:ss:xxx>``).
_SPLAYER_ENH_TAG_RE = re.compile(
    r'<\s*(\d{1,3})\s*:\s*(\d{1,2})(?:\.(\d{1,3})|:(\d{1,3}))?\s*>')
# SPlayer-Next reads ``[ti:]``/``[ar:]`` in the first 4096 bytes of a local LRC.
_SPLAYER_LRC_HEADER_KEYS = (
    'ti', 'ar', 'al', 'by', 'offset', 'kana', 're', 've', 'length', 'id', 'hash',
    'sign', 'language', 'tool', 'encoding')
_SPLAYER_FILENAME_BAD_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_SPLAYER_LOCAL_LYRIC_DIRNAME = 'splayer_lyrics'
_SPLAYER_TRANS_MATCH_MS = 80
_SPLAYER_RESERVED_NAMES = frozenset((
    'con', 'prn', 'aux', 'nul', 'com1', 'com2', 'com3', 'com4', 'com5', 'com6',
    'com7', 'com8', 'com9', 'lpt1', 'lpt2', 'lpt3', 'lpt4', 'lpt5', 'lpt6',
    'lpt7', 'lpt8', 'lpt9'))



def _splayer_default_cfg():
    return {'enabled': False, 'host': SPLAYER_DEFAULT_HOST,
            'port': SPLAYER_DEFAULT_PORT, 'auto_discover': True,
            'bridge_port': SPLAYER_BRIDGE_DEFAULT_PORT}


def _splayer_as_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value or '').strip().lower()
    if text in ('1', 'true', 'yes', 'on', 'enabled', '启用', '开启'):
        return True
    if text in ('0', 'false', 'no', 'off', 'disabled', '关闭', ''):
        return False
    return bool(default)


def _splayer_as_port(value, default=SPLAYER_DEFAULT_PORT):
    if isinstance(value, float) and not value.is_integer():
        return int(default)
    try:
        port = int(value)
    except Exception:
        return int(default)
    if port < 1024 or port > 65535:
        return int(default)
    return port


def _splayer_coerce_cfg(section):
    """Normalize one ``splayer_direct`` section; never raises."""
    out = _splayer_default_cfg()
    if not isinstance(section, dict):
        return out
    if 'enabled' in section:
        out['enabled'] = _splayer_as_bool(section.get('enabled'), False)
    host = str(section.get('host') or '').strip()
    if host:
        out['host'] = host
    if 'port' in section:
        out['port'] = _splayer_as_port(section.get('port'), SPLAYER_DEFAULT_PORT)
    if 'auto_discover' in section:
        out['auto_discover'] = _splayer_as_bool(section.get('auto_discover'), True)
    if 'bridge_port' in section:
        # Old settings documents have no bridge_port: keep the documented default
        # instead of disabling the status service for existing users.
        out['bridge_port'] = _splayer_as_port(
            section.get('bridge_port'), SPLAYER_BRIDGE_DEFAULT_PORT)
    return out


def splayer_direct_cfg(peek=False):
    """Public accessor for the ``splayer_direct`` settings section.

    ``peek=True`` is the renderer/taskbar hot-path variant: it only uses the
    in-memory settings cache and never performs a disk stat.
    """
    try:
        data = _load_raw_settings(peek=True) if peek else load_ext_settings()
        section = data.get('splayer_direct') if isinstance(data, dict) else {}
        out = _splayer_coerce_cfg(section)
    except Exception:
        out = _splayer_default_cfg()
    try:
        with _SPLAYER['lock']:
            _SPLAYER['enabled'] = bool(out.get('enabled'))
            _SPLAYER['cfg_at'] = time.monotonic()
    except Exception:
        pass
    return out


def _splayer_enabled_fast():
    """Cheap hot-path enabled test (1 s cache, then settings cache)."""
    now = time.monotonic()
    try:
        with _SPLAYER['lock']:
            enabled = _SPLAYER.get('enabled')
            checked = float(_SPLAYER.get('cfg_at') or -1e9)
    except Exception:
        enabled, checked = None, -1e9
    if enabled is not None and now - checked < 1.0:
        return bool(enabled)
    try:
        return bool(splayer_direct_cfg(peek=True).get('enabled'))
    except Exception:
        return False


def _splayer_settings_candidates():
    """Known read-only locations of SPlayer-Next's settings document."""
    out = []
    appdata = str(os.environ.get('APPDATA') or '').strip()
    if appdata:
        out.append(os.path.join(appdata, 'SPlayer-Next', 'app-data', 'config',
                                'settings.json'))
    out.append(r'D:\S\SPlayer-Next\UserData\app-data\config\settings.json')
    return out


def _splayer_plugins_root_candidates():
    """Return registry locations associated with an existing settings file or app-data."""
    roots = []
    for settings_path in _splayer_settings_candidates():
        app_data = os.path.dirname(os.path.dirname(os.fspath(settings_path)))
        root = os.path.join(app_data, 'plugins')
        if root not in roots and (os.path.isfile(settings_path) or os.path.isdir(app_data)):
            roots.append(root)
    return roots


def _splayer_resolve_plugins_root(create_if_app_present=False):
    candidates = _splayer_plugins_root_candidates()
    if candidates:
        return candidates[0]
    appdata = str(os.environ.get('APPDATA') or '').strip()
    if appdata and create_if_app_present:
        app_dir = os.path.join(appdata, 'SPlayer-Next')
        if os.path.isdir(app_dir):
            return os.path.join(app_dir, 'app-data', 'plugins')
    return None


def _splayer_port_from_api(value, depth=0):
    if depth > 4:
        return None
    if isinstance(value, dict):
        for key in ('port', 'apiPort', 'httpPort', 'externalPort'):
            if key in value:
                port = _splayer_as_port(value.get(key), 0)
                if port:
                    return port
        for nested in value.values():
            port = _splayer_port_from_api(nested, depth + 1)
            if port:
                return port
    elif isinstance(value, (int, float, str)):
        port = _splayer_as_port(value, 0)
        if port:
            return port
    return None


def _splayer_find_external_api_port(node, depth=0):
    if depth > 6:
        return None
    if isinstance(node, dict):
        for key in ('externalApi', 'external_api', 'external-api',
                    'externalAPIConfig', 'ExternalApi'):
            if key in node:
                port = _splayer_port_from_api(node.get(key))
                if port:
                    return port
        for key, value in node.items():
            flat = re.sub(r'[\s_\-]+', '', str(key or '')).lower()
            if flat in ('externalapi.port', 'externalapiport', 'externalapihttpport'):
                port = _splayer_as_port(value, 0)
                if port:
                    return port
            if flat in ('externalapi', 'externalapiconfig'):
                port = _splayer_port_from_api(value)
                if port:
                    return port
        for value in list(node.values())[:200]:
            port = _splayer_find_external_api_port(value, depth + 1)
            if port:
                return port
    elif isinstance(node, list):
        for value in list(node)[:50]:
            port = _splayer_find_external_api_port(value, depth + 1)
            if port:
                return port
    return None


def _splayer_discover_port(force=False):
    """Read ``externalApi.port`` from SPlayer-Next's settings, or None."""
    now = time.monotonic()
    if (not force
            and now - float(_SPLAYER_DISCOVER.get('at') or -1e9) < _SPLAYER_DISCOVER_TTL):
        return _SPLAYER_DISCOVER.get('port')
    port = None
    for path in _splayer_settings_candidates():
        try:
            data = _read_json(path, None)
        except Exception:
            data = None
        if not isinstance(data, (dict, list)):
            continue
        try:
            port = _splayer_find_external_api_port(data)
        except Exception:
            port = None
        if port:
            break
    _SPLAYER_DISCOVER['at'] = now
    _SPLAYER_DISCOVER['port'] = port
    return port


def _splayer_bridge(auto_start=False):
    """Get (and optionally start) the process-wide bridge singleton."""
    try:
        with _SPLAYER['lock']:
            bridge = _SPLAYER.get('bridge')
            if bridge is None:
                bridge = SPlayerDirectBridge()
                _SPLAYER['bridge'] = bridge
    except Exception:
        return None
    if auto_start:
        try:
            bridge.ensure_started()
        except Exception as exc:
            with _SPLAYER['lock']:
                _SPLAYER['last_error'] = '%s: %s' % (type(exc).__name__, exc)
            log('SPlayer直连桥接启动失败', exc=exc)
    return bridge


def _splayer_stop():
    """Stop the daemon bridge and drop takeover ownership."""
    try:
        with _SPLAYER['lock']:
            bridge = _SPLAYER.get('bridge')
            _SPLAYER['takeover_active'] = False
            _SPLAYER['enabled'] = False
            _SPLAYER['cfg_at'] = time.monotonic()
    except Exception:
        bridge = None
    if bridge is not None:
        try:
            # UI callers must not wait on a socket that is already in flight.
            bridge.stop(wait=False)
        except Exception:
            pass


def splayer_direct_status():
    """Public read-only diagnostic snapshot (never starts the bridge)."""
    cfg = splayer_direct_cfg(peek=True)
    try:
        with _SPLAYER['lock']:
            bridge = _SPLAYER.get('bridge')
            takeover = bool(_SPLAYER.get('takeover_active'))
    except Exception:
        bridge, takeover = None, False
    info = {}
    if bridge is not None:
        try:
            info = bridge.status()
        except Exception:
            info = {}
    fallback_base = 'http://%s:%d' % (
        cfg.get('host') or SPLAYER_DEFAULT_HOST, _splayer_as_port(cfg.get('port')))
    out = {
        'enabled': bool(cfg.get('enabled')),
        'host': cfg.get('host'),
        'port': cfg.get('port'),
        'bridge_port': _splayer_as_port(
            cfg.get('bridge_port'), SPLAYER_BRIDGE_DEFAULT_PORT),
        'auto_discover': bool(cfg.get('auto_discover')),
        'online': bool(info.get('online')),
        'state': info.get('state') or 'offline',
        'title': info.get('title') or '',
        'artist': info.get('artist') or '',
        'track_id': info.get('track_id') or '',
        'track_path': info.get('track_path') or '',
        'track_source': info.get('track_source') or '',
        'position_ms': info.get('position_ms'),
        'duration_ms': info.get('duration_ms'),
        'lyric_cached': bool(info.get('lyric_cached')),
        'lyric_empty': bool(info.get('lyric_empty')),
        'lyric_fetching': bool(info.get('lyric_fetching')),
        # 1.18.0: the panel's 700 ms refresh compares this revision to put a
        # newly polled *or pushed* lyric on screen.  It was missing before, so
        # the auto-refresh branch could never observe a change.
        'lyric_revision': int(info.get('lyric_revision') or 0),
        'word_timed': bool(info.get('word_timed')),
        'has_translation': bool(info.get('has_translation')),
        'lyric_line_count': info.get('lyric_line_count') or 0,
        'thread_alive': bool(info.get('thread_alive')),
        'effective_host': info.get('host') or cfg.get('host'),
        'effective_port': info.get('port') or cfg.get('port'),
        'base_url': info.get('base_url') or fallback_base,
        'active': bool(takeover and info.get('online')),
        'failures': int(info.get('failures') or 0),
        'last_error': info.get('last_error') or '',
    }
    return out


def _splayer_lrc_timestamp(ms):
    ms = max(0, int(round(ms or 0)))
    minute, rem = divmod(ms, 60000)
    second, milli = divmod(rem, 1000)
    return '%02d:%02d.%03d' % (minute, second, milli)


def _splayer_lrc_line(ms, text):
    return '[%s]%s' % (_splayer_lrc_timestamp(ms), str(text or ''))


def _splayer_number(value, default=None):
    try:
        number = float(value)
    except Exception:
        return default
    if not math.isfinite(number):
        return default
    return number


def _splayer_words_of(row):
    words = row.get('words') if isinstance(row, dict) else None
    if not isinstance(words, list):
        return []
    out = []
    for item in words:
        if isinstance(item, dict):
            text = str(item.get('word') or item.get('text') or '')
            if not text:
                continue
            out.append({'word': text.replace('\r', ' ').replace('\n', ' '),
                        'start': _splayer_number(item.get('startTime')),
                        'end': _splayer_number(item.get('endTime'))})
        elif isinstance(item, str) and item:
            out.append({'word': item.replace('\r', ' ').replace('\n', ' '),
                        'start': None, 'end': None})
    return out


def _splayer_words_timed(words):
    """True when at least two words carry strictly increasing absolute starts."""
    if not isinstance(words, list) or len(words) < 2:
        return False
    starts = [word.get('start') for word in words]
    if len([start for start in starts if start is not None]) < 2:
        return False
    previous = None
    for start in starts:
        if start is None:
            continue
        if previous is not None and start <= previous:
            return False
        previous = start
    return True


def _splayer_prepare_words(words, line_start, line_end):
    """Normalize absolute word clocks so malformed API rows stay renderable."""
    if not words:
        return []
    prepared = []
    previous_end = max(0, int(round(line_start or 0)))
    for index, word in enumerate(words):
        start = word.get('start')
        if start is None:
            start = previous_end
        start = max(0, int(round(start)))
        end = word.get('end')
        if end is None or end <= start:
            following = None
            for nxt in words[index + 1:]:
                value = nxt.get('start')
                if value is not None and value > start:
                    following = value
                    break
            if following is not None:
                end = following
            elif line_end and line_end > start:
                end = line_end
            else:
                end = start + 1000
        end = max(start + 1, int(round(end)))
        prepared.append({'word': str(word.get('word') or ''),
                         'start': start, 'end': end})
        previous_end = end
    previous_start = -1
    for word in prepared:
        if word['start'] < previous_start:
            word['start'] = previous_start
        previous_start = word['start']
    return prepared


def _splayer_row_is_bg(row):
    """True for an SPlayer-Next background-harmony / backing-vocal row."""
    if not isinstance(row, dict):
        return False
    for key in ('isBG', 'isBg', 'isbg', 'bg', 'background'):
        if key in row and _splayer_as_bool(row.get(key), False):
            return True
    return False


@functools.lru_cache(maxsize=2048)
def _bilingual_dedup_norm(text):
    """Comparison only. Keep the original spelling, punctuation and word clocks for display."""
    text = unicodedata.normalize('NFKC', str(text or '')).casefold()
    return ''.join(ch for ch in text if ch.isalnum())


_BILINGUAL_HAN = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U0002fa1f]')


def _is_mostly_han(text):
    value = _bilingual_dedup_norm(text)
    return bool(value) and len(_BILINGUAL_HAN.findall(value)) * 2 > len(value)


def _bilingual_contains(main, trans):
    """Arguments are normalized. Don't swallow a single character inside a longer line."""
    return bool(trans) and (main == trans or (len(trans) >= 2 and trans in main))


def _bilingual_same_translation(left, right):
    return _bilingual_contains(left, right) or _bilingual_contains(right, left)


@functools.lru_cache(maxsize=1024)
def _bilingual_duplicate(original, translated):
    main = _bilingual_dedup_norm(original)
    trans = _bilingual_dedup_norm(translated)
    if _bilingual_contains(main, trans):
        return True
    if not (_is_mostly_han(main) and _is_mostly_han(trans)):
        return False
    if _bilingual_contains(trans, main):
        return True
    # Require ordered overlap, not just the same vocabulary in a different order.
    longest = max(len(main), len(trans))
    if longest > 512 or min(len(main), len(trans)) * 4 < longest * 3:
        return False
    from difflib import SequenceMatcher
    blocks = SequenceMatcher(None, main, trans, autojunk=False).get_matching_blocks()
    return sum(block.size for block in blocks) * 4 >= longest * 3


def _splayer_dedup_bilingual_rows(parsed):
    """Resolve split translations while the provider's original timestamps are intact."""
    kept = []
    previous_trans = ''
    for row in parsed:
        text = _bilingual_dedup_norm(row['text'])
        trans = _bilingual_dedup_norm(row['translated'])
        previous = kept[-1] if kept else None
        if previous and abs(row['start'] - previous['start']) < _VOCAL_MIN_GAP_MS:
            if ((not trans or text == trans) and _is_mostly_han(text)
                    and not _vocal_is_production_credit(row['text'])):
                lead = _bilingual_dedup_norm(previous['text'])
                if (any(ch.isalpha() and not _BILINGUAL_HAN.fullmatch(ch) for ch in lead)
                        and not _vocal_is_production_credit(previous['text'])
                        and (not previous_trans or _bilingual_same_translation(previous_trans, text))):
                    if not previous_trans and not _bilingual_contains(lead, text):
                        previous['translated'] = row['text']
                        previous_trans = text
                    continue
            if _bilingual_same_translation(previous_trans, trans):
                row['translated'] = ''
        if _bilingual_contains(text, trans):
            row['translated'] = ''
            trans = ''
        # Retain the comparison value across consecutive backing voices.
        previous_trans = trans
        kept.append(row)
    return kept


def splayer_format_lyrics(payload):
    """Convert an SPlayer-Next ``/api/lyrics`` payload into renderable text.

    Returns ``(main_lyric, trans_lrc, duration_sec, word_timed)``:

    * word-timed rows become standard NetEase YRC
      ``[line_start,line_dur](word_start,word_dur,0)word...``;
    * ordinary rows become high precision LRC ``[mm:ss.xxx]text``;
    * ``translatedLyric`` rows become a parallel high precision LRC document.

    With 显示语气词/和声 off, ``isBG`` backing rows are skipped.  With it on they
    are kept, and a backing row that shares its lead line's start (or lands
    inside the host parser's 80 ms microburst window) is nudged 85 ms later so
    the downstream LRC/YRC parse cannot merge it away.

    Every malformed timestamp/row is tolerated; this function never raises.
    """
    try:
        if isinstance(payload, str):
            text = payload.strip()
            if text.startswith('{') or text.startswith('['):
                try:
                    payload = json.loads(text)
                except Exception:
                    payload = text
        if isinstance(payload, list):
            rows = payload
            source = {}
            track = {}
            container = {}
        elif isinstance(payload, dict):
            container = payload
            rows = payload.get('lyric')
            if isinstance(rows, str):
                return (rows.strip(), '', 0.0, False)
            if not isinstance(rows, list):
                rows = []
            source = payload.get('source') if isinstance(payload.get('source'), dict) else {}
            track = payload.get('track') if isinstance(payload.get('track'), dict) else {}
        else:
            return ('', '', 0.0, False)

        show_vocalizations = show_vocalizations_enabled()
        source_word_timed = _splayer_as_bool(source.get('wordTimed'), False)
        parsed = []
        any_word_timed = False
        for row in rows:
            if not isinstance(row, dict):
                continue
            is_bg = _splayer_row_is_bg(row)
            if is_bg and not show_vocalizations:
                continue
            words = _splayer_words_of(row)
            row_word_timed = _splayer_words_timed(words)
            if row_word_timed:
                any_word_timed = True
            start = _splayer_number(row.get('startTime'))
            if start is None and words:
                starts = [word.get('start') for word in words
                          if word.get('start') is not None]
                if starts:
                    start = min(starts)
            if start is None:
                continue
            start = max(0, int(round(start)))
            end = _splayer_number(row.get('endTime'))
            if end is None:
                ends = [word.get('end') for word in words
                        if word.get('end') is not None]
                word_starts = [word.get('start') for word in words
                               if word.get('start') is not None]
                if ends:
                    end = max(ends)
                elif word_starts:
                    end = max(word_starts)
            end = max(start + 1, int(round(end))) if end is not None else start + 1000
            text = ''.join(str(word.get('word') or '') for word in words).strip()
            full_text = str(row.get('text') or row.get('content') or
                            row.get('lyric') or '').strip()
            duet_text = _complete_duet_text(text, full_text)
            if duet_text:
                text, words = duet_text, []
            elif not text:
                text = full_text
            text = re.sub(r'[\r\n]+', ' ', text).strip()
            translated = str(row.get('translatedLyric') or '')
            translated = re.sub(r'[\r\n]+', ' ', translated).strip()
            parsed.append({'start': start, 'end': end, 'words': words,
                           'text': text, 'translated': translated,
                           'is_bg': bool(is_bg)})

        parsed = _splayer_dedup_bilingual_rows(parsed)
        if show_vocalizations:
            # Keep same-start / sub-85 ms backing rows readable through the LRC
            # parser's ``by_time`` overwrite and its <80 ms microburst merge.
            previous = None
            for item in parsed:
                if previous is not None and item['text']:
                    gap = item['start'] - previous['start']
                    same_text = item['text'] == previous['text']
                    if (-_VOCAL_MIN_GAP_MS < gap < _VOCAL_MIN_GAP_MS
                            and (item['is_bg'] or not same_text)
                            and not _vocal_is_production_credit(item['text'])):
                        delta = previous['start'] + _VOCAL_MIN_GAP_MS - item['start']
                        if delta > 0:
                            item['start'] += delta
                            item['end'] = max(item['start'] + 1, item['end'] + delta)
                            if item['words']:
                                item['words'] = [
                                    {'word': word.get('word') or '',
                                     'start': (word.get('start') + delta
                                               if word.get('start') is not None else None),
                                     'end': (word.get('end') + delta
                                             if word.get('end') is not None else None)}
                                    for word in item['words']]
                previous = item

        main_lines = []
        trans_lines = []
        max_end = 0
        yrc_emitted = False
        for item in parsed:
            start, end = item['start'], item['end']
            words = item['words']
            use_yrc = False
            if words and (source_word_timed or _splayer_words_timed(words)):
                if all(word.get('start') is not None for word in words):
                    use_yrc = True
            if use_yrc:
                prepared = _splayer_prepare_words(words, start, end)
                tokens = []
                for word in prepared:
                    label = str(word.get('word') or '')
                    if not label:
                        continue
                    tokens.append('(%d,%d,0)%s' % (
                        word['start'], max(1, int(word['end'] - word['start'])), label))
                if tokens:
                    line_end = end
                    if prepared:
                        line_end = max(line_end, max(word['end'] for word in prepared))
                    main_lines.append('[%d,%d]%s' % (
                        start, max(1, int(line_end - start)), ''.join(tokens)))
                    yrc_emitted = True
                else:
                    if item['text']:
                        main_lines.append(_splayer_lrc_line(start, item['text']))
            elif item['text']:
                main_lines.append(_splayer_lrc_line(start, item['text']))
            if item['translated']:
                trans_lines.append(_splayer_lrc_line(start, item['translated']))
            max_end = max(max_end, int(end))
            for word in words:
                value = word.get('end')
                if value is not None:
                    max_end = max(max_end, int(round(value)))

        duration_ms = 0
        if isinstance(track, dict):
            duration_ms = _splayer_number(track.get('duration'), 0) or 0
        if not duration_ms and isinstance(container, dict):
            duration_ms = _splayer_number(container.get('duration'), 0) or 0
            if not duration_ms:
                duration_ms = _splayer_number(container.get('durationMs'), 0) or 0
        if not duration_ms:
            duration_ms = max_end
        duration_sec = round(max(0.0, float(duration_ms)) / 1000.0, 3)
        return ('\n'.join(main_lines).strip(),
                '\n'.join(trans_lines).strip(),
                duration_sec, bool(any_word_timed or yrc_emitted))
    except Exception:
        return ('', '', 0.0, False)


def _splayer_yrc_to_enhanced(yrc_text):
    """Internal fallback: YRC -> Enhanced-LRC (``<mm:ss.xxx>word<...>``)."""
    out = []
    for raw in str(yrc_text or '').replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        line = raw.strip()
        if not line:
            continue
        match = _SPLAYER_YRC_LINE_RE.match(line)
        if not match:
            if _vocal_line_timestamps(line)[0] or _VOCAL_LRC_METADATA_RE.match(line):
                out.append(line)
            continue
        line_start = max(0, int(match.group(1)))
        body = match.group(3) or ''
        words = list(_SPLAYER_YRC_WORD_RE.finditer(body))
        parts = [body[:words[0].start()] if words else body]
        for word in words:
            start = max(0, int(word.group(1)))
            duration = max(0, int(word.group(2)))
            label = str(word.group(3) or '')
            if not label:
                continue
            parts.append('<%s>%s<%s>' % (
                _splayer_lrc_timestamp(start), label,
                _splayer_lrc_timestamp(start + duration)))
        if any(parts):
            out.append('[%s]%s' % (_splayer_lrc_timestamp(line_start), ''.join(parts)))
    return '\n'.join(out).strip()


def _splayer_to_renderable(main_lyric, word_timed):
    """Use the host's YRC converter when this LimbusLyric build has one.

    The SPlayer bridge always stores the standard YRC requested by the public
    helper.  Older LimbusLyric builds render Enhanced-LRC rather than raw YRC, so
    at the integration boundary we convert only when the host exposes that
    capability.  Unit tests (no host parser) see the untouched YRC contract.
    """
    if not word_timed or not str(main_lyric or '').strip():
        return str(main_lyric or '')
    try:
        # Older host converters strip ordinary LRC rows from mixed YRC payloads.
        if any(_vocal_line_timestamps(line)[0] for line in main_lyric.splitlines()):
            return _splayer_yrc_to_enhanced(main_lyric)
        converter = _G.get('_yrc_to_enhanced_lrc')
        if callable(converter):
            rendered = str(converter(main_lyric) or '').strip()
            if rendered:
                return rendered
        if callable(_G.get('parse_lrc')) or callable(_G.get('_parse_enhanced_body')):
            rendered = _splayer_yrc_to_enhanced(main_lyric)
            if rendered:
                return rendered
    except Exception:
        pass
    return str(main_lyric or '')


def _splayer_title_match(song_name, title):
    query = str(song_name or '').strip()
    candidate = str(title or '').strip()
    if not query or not candidate:
        return False
    if _clean(query) and _clean(query) == _clean(candidate):
        return True
    try:
        return _title_score(query, candidate) >= 92
    except Exception:
        return False


# --------------------------------------------------------------------------------------
# SPlayer-Next plugin status / wake endpoint (1.15.1)
#
# The SPlayer-Next local plugin polls ``/status`` and POSTs ``/notify`` on
# track/lyric/play-state changes.  The server is loopback-only, lazy, and its
# failure (most often an occupied port) must never disturb the host app.
# --------------------------------------------------------------------------------------
class _SPlayerStatusHTTPServer(ThreadingHTTPServer):
    """Threading HTTP server that reports an already-listening port as an error."""

    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second listener steal an occupied port, so
    # keep the strict bind there.  POSIX reuse only affects TIME_WAIT sockets.
    allow_reuse_address = (os.name != 'nt')


def _splayer_status_payload(bridge):
    st = {}
    try:
        if bridge is not None:
            st = bridge.status() or {}
    except Exception:
        st = {}
    if not isinstance(st, dict):
        st = {}
    try:
        position_ms = int(st.get('position_ms') or 0)
    except Exception:
        position_ms = 0
    online = bool(st.get('online'))
    return {
        'ok': True,
        'app': 'LimbusLyric',
        'ext_version': EXT_VERSION,
        'connected': online,
        'splayer_online': online,
        'splayer_state': str(st.get('state') or 'offline'),
        'title': str(st.get('title') or ''),
        'artist': str(st.get('artist') or ''),
        'track_path': str(st.get('track_path') or ''),
        'track_source': str(st.get('track_source') or ''),
        'lyric_cached': bool(st.get('lyric_cached')),
        'lyric_empty': bool(st.get('lyric_empty')),
        'word_timed': bool(st.get('word_timed')),
        'position_ms': position_ms,
    }


_SPLAYER_BRIDGE_PROTOCOL = 'limbus-splayer-v2'
_SPLAYER_BRIDGE_ORIGINS = frozenset({
    'tauri://localhost', 'http://tauri.localhost', 'https://tauri.localhost',
    'app://splayer', 'app://splayer-next',
    'http://localhost:1420', 'http://127.0.0.1:1420',
})
_SPLAYER_BRIDGE_HEADERS = frozenset({
    'content-type', 'x-limbus-bridge', 'x-limbus-client', 'x-limbus-token',
    'x-limbus-relay-token',
})
_SPLAYER_REQUEST_TIMEOUT = 2.0
_SPLAYER_EVENTS = frozenset({'trackChange', 'lyricChange', 'playStateChange'})


def _splayer_plugin_track_key(track):
    if not isinstance(track, dict):
        return ''
    ident = str(track.get('id') or '').strip()
    if ident:
        return 'id:' + ident
    for name in ('path', 'filePath', 'file_path', 'localPath'):
        value = track.get(name)
        if isinstance(value, str) and value.strip():
            return 'path:' + value.strip().replace(chr(92), '/')
    return ''


class _SPlayerRequestError(Exception):
    def __init__(self, status, error):
        super().__init__(error)
        self.status = status
        self.error = error


# LimbusLyric AI relay integration v1.5
# LimbusLyric AI relay reliability integration
# LimbusLyric AI relay transport compatibility
import ipaddress as _splayer_relay_ip

_SPLAYER_AI_RELAY_FAKE_IP = (_splayer_relay_ip.ip_network('198.18.0.0/15'),
                            _splayer_relay_ip.ip_network('fc00::/18'),
                            _splayer_relay_ip.ip_network('2001:2::/48'))
_SPLAYER_AI_RELAY_HEADERS = frozenset({'content-type', 'authorization', 'x-api-key', 'anthropic-version', 'accept'})
_SPLAYER_AI_RELAY_LIMIT = 4 * 1024 * 1024
_SPLAYER_AI_RELAY_ID = re.compile(r'[a-f0-9]{32}')
_SPLAYER_AI_DNS_SLOTS = threading.BoundedSemaphore(4)


class _SPlayerRelayError(Exception):
    pass


def _splayer_relay_public_ip(address):
    import ipaddress

    return (address.is_global and not address.is_multicast and not address.is_reserved
            and not address.is_link_local and not address.is_loopback
            and (address.version == 4 or (
                not address.ipv4_mapped and not address.sixtofour and not address.teredo and not address.is_site_local
                and address not in ipaddress.IPv6Network('64:ff9b::/96'))))


def _splayer_relay_request(payload):
    import ipaddress
    from urllib.parse import parse_qsl, urlsplit

    url = payload.get('url')
    if (not isinstance(url, str) or not 0 < len(url) <= 4096 or not url.isascii()
            or re.search(r'[\x00-\x20\x7f\\]', url)):
        raise _SPlayerRequestError(400, 'relay-url-denied')
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
        if (not host or not re.fullmatch(r'[a-z0-9.:-]+', host) or parsed.username is not None
                or parsed.password is not None or parsed.fragment or port == 0):
            raise ValueError
        local = host in ('localhost', '127.0.0.1', '::1')
        tls = parsed.scheme == 'https'
        if not tls and not (local and parsed.scheme == 'http'):
            raise ValueError
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if not local and (host.rstrip('.') == 'localhost' or (literal and not _splayer_relay_public_ip(literal))):
            raise ValueError
    except ValueError:
        raise _SPlayerRequestError(400, 'relay-url-denied') from None

    headers = payload.get('headers')
    if not isinstance(headers, dict):
        raise _SPlayerRequestError(400, 'invalid-relay-headers')
    outbound = {}
    redactions = set()
    try:
        for name, value in headers.items():
            key = name.lower()
            if (key not in _SPLAYER_AI_RELAY_HEADERS or key in outbound or not isinstance(value, str)
                    or len(value) > 8192 or re.search(r'[\x00-\x1f\x7f]', value)):
                raise _SPlayerRequestError(400, 'invalid-relay-headers')
            value.encode('latin-1')
            outbound[key] = value
            if key in ('authorization', 'x-api-key') and value.strip():
                redactions.add(value.strip())
                if key == 'authorization' and ' ' in value.strip():
                    redactions.add(value.strip().split(maxsplit=1)[1])
        for name, value in parse_qsl(parsed.query, max_num_fields=128):
            if value and name.lower() in ('key', 'api-key', 'api_key', 'access_token', 'token'):
                redactions.add(value)
        outbound.setdefault('content-type', 'application/json')
        body = payload.get('body')
        if isinstance(body, str):
            body = json.loads(body)
        if not isinstance(body, dict):
            raise ValueError
        data = json.dumps(body, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')
        if len(data) > 524288:
            raise ValueError
        timeout = payload.get('timeoutSec')
        timeout = min(600, max(15, timeout)) if type(timeout) is int else 120
        return (url, data, dict(outbound)), (host, port or (443 if tls else 80), local, tls), tuple(redactions), timeout
    except (ValueError, RecursionError, UnicodeError):
        raise _SPlayerRequestError(400, 'invalid-relay-payload') from None
    finally:
        outbound.clear()
        headers.clear()


def _splayer_relay_proxy():
    from urllib.parse import unquote, urlsplit
    from urllib.request import getproxies

    for path in _splayer_local_lyric_settings_candidates():
        settings = _read_json(path, None)
        if not isinstance(settings, dict):
            continue
        system = settings.get('system')
        if not isinstance(system, dict):
            continue
        config = system.get('networkProxy')
        if not isinstance(config, dict):
            continue
        protocol = config.get('protocol')
        if protocol == 'off' or config.get('enabled') is False or config.get('enable') is False:
            break
        host, port = config.get('host'), config.get('port')
        if (protocol not in ('http', 'https') or not isinstance(host, str)
                or not re.fullmatch(r'[a-zA-Z0-9.:%\[\]-]+', host)
                or not re.fullmatch(r'[0-9]{1,5}', str(port)) or not 1 <= int(port) <= 65535):
            raise _SPlayerRelayError('relay-proxy-unavailable')
        host = host[1:-1] if host.startswith('[') and host.endswith(']') else host
        return host, int(port), protocol == 'https', None
    proxies = getproxies()
    value = proxies.get('https') or proxies.get('http')
    if not value:
        return None
    try:
        parsed = urlsplit(value if '://' in value else 'http://' + value)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname
                or not re.fullmatch(r'[a-z0-9.:%-]+', parsed.hostname)
                or parsed.port == 0 or parsed.query or parsed.fragment or parsed.path not in ('', '/')):
            raise ValueError
        authorization = None
        if parsed.username is not None:
            credentials = unquote(parsed.username) + ':' + unquote(parsed.password or '')
            authorization = base64.b64encode(credentials.encode('utf-8'))
        return parsed.hostname, parsed.port or (443 if parsed.scheme == 'https' else 80), parsed.scheme == 'https', authorization
    except (ValueError, UnicodeError):
        raise _SPlayerRelayError('relay-proxy-unavailable') from None


def _splayer_relay_public_hostname(host):
    host = host.removesuffix('.')
    labels = host.split('.')
    return (len(host) <= 253 and len(labels) >= 2
            and not host.endswith(('.local', '.localhost', '.internal', '.home.arpa'))
            and all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in labels)
            and not all(re.fullmatch(r'(?:[0-9]+|0x[0-9a-f]+)', label) for label in labels))


def _splayer_relay_proxy_target(host, port):
    import ipaddress

    host = host.rstrip('.')
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if not _splayer_relay_public_hostname(host):
            raise _SPlayerRelayError('relay-url-denied') from None
        return '%s:%d' % (host, port)
    if not _splayer_relay_public_ip(address):
        raise _SPlayerRelayError('relay-url-denied')
    return '[%s]:%d' % (host, port) if address.version == 6 else '%s:%d' % (host, port)


def _splayer_relay_dns(host, port, changed, result):
    import socket

    addresses = []
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except Exception:
        pass
    finally:
        _SPLAYER_AI_DNS_SLOTS.release()
    with changed:
        result.append(addresses)
        changed.notify_all()


def _splayer_relay_addresses(job, host, port, *, public_only, allow_fake_ip=False):
    import ipaddress
    import socket

    if not public_only and host == 'localhost':
        return [(socket.AF_INET, ('127.0.0.1', port)), (socket.AF_INET6, ('::1', port, 0, 0))]
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if public_only and not _splayer_relay_public_ip(literal):
            raise _SPlayerRelayError('relay-url-denied')
        if literal.version == 4:
            return [(socket.AF_INET, (host, port))]
        if not literal.scope_id:
            return [(socket.AF_INET6, (host, port, 0, 0))]

    # The OS resolver may block. Its thread sees only a hostname, port and reply slot.
    with job.condition:
        job.remaining()
        if not _SPLAYER_AI_DNS_SLOTS.acquire(blocking=False):
            raise _SPlayerRelayError('relay-dns-busy')
        result = []
        try:
            threading.Thread(target=_splayer_relay_dns, args=(host, port, job.condition, result),
                             name='SPlayerAiRelayDNS', daemon=True).start()
        except Exception:
            _SPLAYER_AI_DNS_SLOTS.release()
            raise
        while not result:
            job.condition.wait(job.remaining())
        job.remaining()
    addrs = []
    fake_ip_allowed = public_only and allow_fake_ip and _splayer_relay_public_hostname(host)
    for family, _, _, _, address in result[0]:
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        if public_only:
            ip = ipaddress.ip_address(address[0])
            if not (_splayer_relay_public_ip(ip)
                    or (fake_ip_allowed and any(ip in network for network in _SPLAYER_AI_RELAY_FAKE_IP))):
                raise _SPlayerRelayError('relay-url-denied')
        if (family, address) not in addrs and len(addrs) < 16:
            addrs.append((family, address))
    if not addrs:
        raise _SPlayerRelayError('relay-unreachable')
    return addrs


def _splayer_relay_connect(job, addrs):
    import errno
    import select
    import socket

    connecting = {errno.EINPROGRESS, errno.EALREADY, errno.EWOULDBLOCK}
    connecting.update(getattr(errno, name) for name in ('WSAEINPROGRESS', 'WSAEWOULDBLOCK') if hasattr(errno, name))
    for family, address in addrs:
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            job.watch(sock)
            sock.setblocking(False)
            result = sock.connect_ex(address)  # Use the vetted address rather than resolving again.
            if result in connecting:
                while True:
                    _, writable, failed = select.select([], [sock], [sock], min(0.25, job.remaining()))
                    if writable or failed:
                        result = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                        break
            if result:
                raise OSError(result, 'AI relay connection failed')
            return sock
        except OSError:
            sock.close()
        except BaseException:
            sock.close()
            raise
    raise _SPlayerRelayError('relay-unreachable')


class _SPlayerRelaySocket:
    """Keep reads interruptible on Windows without timing out http.client's buffer."""
    def __init__(self, sock, job):
        self.sock = sock
        self.job = job
        self.reader_owns_socket = False

    def _perform(self, operation, data):
        while True:
            self.sock.settimeout(min(0.25, self.job.remaining()))
            try:
                return operation(data)
            except TimeoutError:
                continue

    def sendall(self, data):
        pending = memoryview(data)
        while pending:
            count = self._perform(self.sock.send, pending)
            if not count:
                raise OSError('AI relay write failed')
            pending = pending[count:]

    def recv(self, size):
        return self._perform(self.sock.recv, size)

    def recv_into(self, buffer):
        return self._perform(self.sock.recv_into, buffer)

    def makefile(self, _mode):
        import io

        connection = self

        class Reader(io.RawIOBase):
            def readable(self):
                return True

            def readinto(self, buffer):
                return connection.recv_into(buffer)

            def close(self):
                try:
                    connection.sock.close()
                finally:
                    super().close()

        reader = io.BufferedReader(Reader())
        self.reader_owns_socket = True
        return reader

    def close(self):
        if not self.reader_owns_socket:
            self.sock.close()


class _SPlayerRelayTLS(_SPlayerRelaySocket):
    """TLS over an already-connected stream, including an HTTPS proxy tunnel."""
    def __init__(self, outer, job, context, host):
        import ssl

        super().__init__(outer, job)
        self.ssl = ssl
        self.incoming, self.outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.engine = context.wrap_bio(self.incoming, self.outgoing, server_hostname=host)
        self._exchange(self.engine.do_handshake)

    def _flush(self):
        while self.outgoing.pending:
            self.sock.sendall(self.outgoing.read())

    def _exchange(self, operation, *args):
        while True:
            self.job.remaining()
            try:
                result = operation(*args)
            except self.ssl.SSLWantWriteError:
                self._flush()
            except self.ssl.SSLWantReadError:
                self._flush()
                data = self.sock.recv(16384)
                if data:
                    self.incoming.write(data)
                else:
                    self.incoming.write_eof()
            else:
                self._flush()
                return result

    def sendall(self, data):
        pending = memoryview(data)
        while pending:
            pending = pending[self._exchange(self.engine.write, pending):]

    def recv(self, size):
        try:
            return self._exchange(self.engine.read, size)
        except (self.ssl.SSLZeroReturnError, self.ssl.SSLEOFError):
            return b''

    def recv_into(self, buffer):
        try:
            return self._exchange(self.engine.read, len(buffer), buffer)
        except (self.ssl.SSLZeroReturnError, self.ssl.SSLEOFError):
            return 0


def _splayer_relay_tunnel(stream, authority, authorization):
    destination = authority.encode('ascii')
    preface = b'CONNECT ' + destination + b' HTTP/1.1\r\nHost: ' + destination + b'\r\n'
    if authorization:
        preface += b'Proxy-Authorization: Basic ' + authorization + b'\r\n'
    stream.sendall(preface + b'\r\n')
    header = bytearray()
    while len(header) < 16384:
        byte = stream.recv(1)
        if not byte:
            break
        header += byte
        if header.endswith(b'\r\n\r\n'):
            if re.match(rb'HTTP/1\.[01] 200(?: |\r\n)', header):
                return
            break
    raise _SPlayerRelayError('relay-proxy-unavailable')


def _splayer_relay_execute(job, prepared, target, redactions):
    import http.client
    import ssl
    from urllib.error import HTTPError
    from urllib.request import (HTTPHandler, HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener)

    host, port, local, tls = target
    proxy = None if local else _splayer_relay_proxy()
    authority = _splayer_relay_proxy_target(host, port) if proxy else None
    public_direct = not local and proxy is None
    addresses = _splayer_relay_addresses(job, *(proxy[:2] if proxy else (host, port)),
                                        public_only=public_direct, allow_fake_ip=public_direct and tls)
    job.remaining()
    url, data, headers = prepared
    try:
        request = Request(url, data=data, headers=headers, method='POST')
    finally:
        headers.clear()

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            raise _SPlayerRelayError('relay-redirect')

    def connection(dns_name, *, timeout, context=None, **_kwargs):
        conn = (http.client.HTTPConnection(dns_name, timeout=timeout) if not tls else
                http.client.HTTPSConnection(dns_name, timeout=timeout, context=context))
        send = conn.request

        def connect():
            sock = _splayer_relay_connect(job, addresses)
            try:
                stream = _SPlayerRelaySocket(sock, job)
                if proxy:
                    if proxy[2]:
                        stream = _SPlayerRelayTLS(stream, job, context, proxy[0])
                    _splayer_relay_tunnel(stream, authority, proxy[3])
                if tls:
                    stream = _SPlayerRelayTLS(stream, job, context, host.rstrip('.'))
                conn.sock = stream
            except BaseException:
                sock.close()
                raise

        def send_and_clear(*args, **kwargs):
            try:
                return send(*args, **kwargs)
            finally:
                request.headers.clear()
                kwargs.get('headers', {}).clear()

        conn.connect = connect
        conn.request = send_and_clear
        return conn

    class PinnedHTTP(HTTPHandler):
        def http_open(self, req):
            return self.do_open(connection, req)

    class PinnedHTTPS(HTTPSHandler):
        def https_open(self, req):
            return self.do_open(connection, req, context=self._context)

    # Redirects and urllib's implicit proxy handling stay disabled. The selected
    # trusted proxy, if any, controls remote DNS for the validated CONNECT name.
    handlers = (PinnedHTTPS(context=ssl.create_default_context()),) if tls else (PinnedHTTP(),)
    opener = build_opener(ProxyHandler({}), NoRedirect(), *handlers)
    opener.addheaders = [('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                                        '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'),
                         ('Accept', 'application/json')]
    try:
        stream = opener.open(request, timeout=job.remaining())
    except HTTPError as exc:
        exc.close()
        if 300 <= exc.code < 400:
            raise _SPlayerRelayError('relay-redirect') from None
        return {'status': exc.code, 'body': ''}
    else:
        with stream:
            data = stream.read(_SPLAYER_AI_RELAY_LIMIT + 1)
            if len(data) > _SPLAYER_AI_RELAY_LIMIT:
                raise _SPlayerRelayError('relay-response-too-large')
            body = data.decode('utf-8-sig', errors='replace')
            if redactions:
                if any(secret in body for secret in redactions):
                    raise _SPlayerRelayError('relay-sensitive-response')
                try:
                    pending = [json.loads(body)]
                except (ValueError, RecursionError):
                    raise _SPlayerRelayError('relay-invalid-response') from None
                while pending:
                    value = pending.pop()
                    if isinstance(value, str) and any(secret in value for secret in redactions):
                        raise _SPlayerRelayError('relay-sensitive-response')
                    if isinstance(value, list):
                        pending.extend(value)
                    elif isinstance(value, dict):
                        pending.extend(value)
                        pending.extend(value.values())
            return {'status': stream.status, 'body': body}
    finally:
        request.headers.clear()
        request.data = None


class _SPlayerRelayJob:
    def __init__(self, condition, origin, timeout, now, request_key):
        self.condition = condition
        self.origin = origin
        self.token = secrets.token_hex(16)
        self.deadline = now + timeout
        self.last_poll = now
        self.request_key = request_key
        self.ack_deadline = None
        self.state = 'running'
        self.result = None
        self.socket = None
        self.waiting = False

    def expiry(self):
        return self.last_poll + 45 if self.ack_deadline is None else self.ack_deadline

    def watch(self, sock):
        with self.condition:
            self.remaining()
            self.socket = sock

    def remaining(self):
        timeout = self.deadline - time.monotonic()
        if self.state != 'running' or timeout <= 0:
            raise _SPlayerRelayError('relay-timeout')
        return timeout

    def interrupt(self):
        import socket

        sock, self.socket = self.socket, None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass


class _SPlayerAiRelay:
    def __init__(self):
        self.changed = threading.Condition()
        self.jobs = {}
        self.requests = {}
        self.workers = 0
        self.reaper = None
        self.running = False

    def open(self):
        with self.changed:
            self.running = True

    def close(self):
        with self.changed:
            self.running = False
            for ident in list(self.jobs):
                self._discard(ident)
            self.requests.clear()
            self.changed.notify_all()

    def _discard(self, ident):
        job = self.jobs.pop(ident)
        if job.request_key is not None:
            self.requests[job.request_key] = (ident, time.monotonic() + 60)
        job.token = ''
        job.state = 'cancelled'
        job.result = None
        job.interrupt()

    def _sweep(self, now):
        for key, (_, expiry) in list(self.requests.items()):
            if expiry is not None and now >= expiry:
                del self.requests[key]
        for ident, job in list(self.jobs.items()):
            if now >= job.expiry():
                self._discard(ident)
            elif job.state == 'running' and now >= job.deadline:
                job.state, job.result = 'error', {'error': 'relay-timeout'}
                job.interrupt()
            else:
                continue
            self.changed.notify_all()

    def _reap(self):
        with self.changed:
            while self.jobs:
                now = time.monotonic()
                self._sweep(now)
                if not self.jobs:
                    break
                next_check = min(min(job.expiry(), job.deadline) if job.state == 'running'
                                 else job.expiry() for job in self.jobs.values())
                self.changed.wait(max(0, next_check - now))
            self.reaper = None

    def start(self, origin, payload):
        try:
            request_id = payload.get('clientRequestId')
            if request_id is not None and (not isinstance(request_id, str)
                                           or not _SPLAYER_AI_RELAY_ID.fullmatch(request_id)):
                raise _SPlayerRequestError(400, 'invalid-relay-request-id')
            prepared, target, redactions, timeout = _splayer_relay_request(payload)
        finally:
            payload.clear()
        request_key = (origin, request_id) if request_id is not None else None
        with self.changed:
            accepted = False
            try:
                if not self.running:
                    raise _SPlayerRequestError(503, 'bridge-unavailable')
                now = time.monotonic()
                self._sweep(now)
                if request_key in self.requests:
                    ident, expiry = self.requests[request_key]
                    if expiry is not None:
                        raise _SPlayerRequestError(409, 'relay-request-closed')
                    return {'ok': True, 'id': ident, 'jobToken': self.jobs[ident].token}
                if self.workers >= 4 or len(self.jobs) >= 8 or (request_key is not None and len(self.requests) >= 128):
                    raise _SPlayerRequestError(429, 'relay-busy')
                if self.reaper is None:
                    reaper = threading.Thread(target=self._reap, name='SPlayerAiRelayCleanup', daemon=True)
                    reaper.start()
                    self.reaper = reaper
                ident = secrets.token_hex(16)
                job = _SPlayerRelayJob(self.changed, origin, timeout, now, request_key)
                self.jobs[ident] = job
                if request_key is not None:
                    self.requests[request_key] = (ident, None)
                self.workers += 1
                try:
                    thread = threading.Thread(target=self._run, args=(job, prepared, target, redactions),
                                              name='SPlayerAiRelayRequest', daemon=True)
                    thread.start()
                except Exception:
                    self.workers -= 1
                    self._discard(ident)
                    raise
                accepted = True
                self.changed.notify_all()
                return {'ok': True, 'id': ident, 'jobToken': job.token}
            except _SPlayerRequestError:
                raise
            except Exception:
                raise _SPlayerRequestError(503, 'bridge-unavailable') from None
            finally:
                if not accepted:
                    prepared[2].clear()

    def _run(self, job, prepared, target, redactions):
        state, result = 'error', {'error': 'relay-unreachable'}
        try:
            response = _splayer_relay_execute(job, prepared, target, redactions)
            state, result = 'done', {'response': response}
        except _SPlayerRelayError as exc:
            state, result = 'error', {'error': str(exc)}
        except Exception:
            pass
        finally:
            prepared[2].clear()
            del redactions
            with self.changed:
                if job.state == 'running':
                    if time.monotonic() >= job.deadline:
                        state, result = 'error', {'error': 'relay-timeout'}
                    job.state, job.result = state, result
                job.interrupt()
                self.workers -= 1
                self.changed.notify_all()

    def _get(self, ident, origin, token):
        if not isinstance(ident, str) or not _SPLAYER_AI_RELAY_ID.fullmatch(ident):
            raise _SPlayerRequestError(400, 'invalid-relay-id')
        self._sweep(time.monotonic())
        job = self.jobs.get(ident)
        if (job is None or job.origin != origin or not _SPLAYER_AI_RELAY_ID.fullmatch(token)
                or not hmac.compare_digest(job.token, token)):
            raise _SPlayerRequestError(403, 'invalid-relay-token')
        return job

    def poll(self, ident, origin, token, wait):
        with self.changed:
            job = self._get(ident, origin, token)
            if job.waiting:
                raise _SPlayerRequestError(429, 'relay-busy')
            job.last_poll = time.monotonic()
            deadline = job.last_poll + wait
            job.waiting = True
            try:
                while job.state == 'running':
                    now = time.monotonic()
                    self._sweep(now)
                    if job.state != 'running' or now >= deadline:
                        break
                    self.changed.wait(max(0, min(job.deadline, deadline) - now))
                reply = {'ok': True, 'state': job.state, **(job.result or {})}
                if job.state in ('done', 'error') and job.ack_deadline is None:
                    job.ack_deadline = time.monotonic() + 30
                return reply
            finally:
                job.waiting = False
                self.changed.notify_all()

    def cancel(self, ident, origin, token, ack=False):
        with self.changed:
            job = self._get(ident, origin, token)
            if ack and job.state not in ('done', 'error'):
                raise _SPlayerRequestError(409, 'relay-not-terminal')
            self._discard(ident)
            self.changed.notify_all()
            return {'ok': True, 'state': 'acknowledged' if ack else 'cancelled'}


def _make_splayer_status_handler(endpoint):
    """Bind origin, credentials and request handling to one listener lifetime."""
    bridge = endpoint._bridge

    class _SPlayerStatusHandler(BaseHTTPRequestHandler):
        server_version = 'LimbusLyricStatus/' + EXT_VERSION
        sys_version = ''

        def setup(self):
            self.request.settimeout(_SPLAYER_REQUEST_TIMEOUT)
            super().setup()

        def log_message(self, fmt, *args):
            return

        def _path_only(self):
            return self.path.partition('?')[0].rstrip('/') or '/'

        def _single_header(self, name):
            values = self.headers.get_all(name, [])
            if len(values) > 1:
                raise _SPlayerRequestError(400, 'duplicate-header')
            return values[0].strip() if values else ''

        def _check_source(self):
            allowed_hosts = {f'127.0.0.1:{endpoint.port}', f'localhost:{endpoint.port}'}
            if self._single_header('Host').lower() not in allowed_hosts:
                raise _SPlayerRequestError(403, 'invalid-host')
            origin = self._single_header('Origin')
            if self.headers.get_all('Origin') and origin not in _SPLAYER_BRIDGE_ORIGINS:
                raise _SPlayerRequestError(403, 'invalid-origin')
            self._cors_origin = origin
            return origin

        def _credentials(self):
            if self._single_header('X-Limbus-Bridge') != _SPLAYER_BRIDGE_PROTOCOL:
                raise _SPlayerRequestError(401, 'bridge-protocol-required')
            client = self._single_header('X-Limbus-Client')
            if not re.fullmatch(r'[a-f0-9]{32}', client):
                raise _SPlayerRequestError(401, 'invalid-client')
            return client, self._single_header('X-Limbus-Token')

        def _write_json(self, status, payload):
            try:
                body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            except (TypeError, ValueError):
                status = 500
                body = b'{"ok":false,"error":"serialization-failed"}'
            try:
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Vary', 'Origin')
                if getattr(self, '_cors_origin', ''):
                    self.send_header('Access-Control-Allow-Origin', self._cors_origin)
                    if self.command == 'OPTIONS' and status == 200:
                        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
                        self.send_header('Access-Control-Allow-Headers',
                                         ', '.join(sorted(_SPLAYER_BRIDGE_HEADERS)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def _error(self, exc):
            self._write_json(exc.status, {'ok': False, 'error': exc.error})

        def do_OPTIONS(self):
            try:
                if not self._check_source():
                    raise _SPlayerRequestError(403, 'origin-required')
                methods = {'/pair': 'GET', '/ping': 'GET', '/status': 'GET',
                           '/notify': 'POST', '/push-lyrics': 'POST', '/push-ai-lyrics': 'POST'}
                methods['/push-ai-review'] = 'POST'
                methods['/save-ai-lyric'] = 'POST'
                methods.update({'/ai-command/poll': 'GET', '/ai-command/result': 'POST'})
                methods.update({'/ai-relay/start': 'POST', '/ai-relay/poll': 'GET',
                                '/ai-relay/cancel': 'POST'})
                requested = {name.strip().lower() for name in
                             self._single_header('Access-Control-Request-Headers').split(',')
                             if name.strip()}
                if (methods.get(self._path_only()) != self._single_header('Access-Control-Request-Method')
                        or not requested <= _SPLAYER_BRIDGE_HEADERS):
                    raise _SPlayerRequestError(403, 'invalid-preflight')
                self._write_json(200, {'ok': True})
            except _SPlayerRequestError as exc:
                self._error(exc)

        def do_GET(self):
            try:
                origin = self._check_source()
                path = self._path_only()
                if path == '/ping':
                    self._write_json(200, {'ok': True, 'app': 'LimbusLyric',
                                           'protocol': _SPLAYER_BRIDGE_PROTOCOL})
                    return
                if path not in ('/pair', '/status', '/ai-command/poll', '/ai-relay/poll'):
                    raise _SPlayerRequestError(404, 'not-found')
                client, token = self._credentials()
                if path == '/pair':
                    token = endpoint.pair(client, origin, token)
                    self._write_json(200, {'ok': True, 'app': 'LimbusLyric',
                                           'protocol': _SPLAYER_BRIDGE_PROTOCOL,
                                           'client': client, 'token': token})
                    return
                if not endpoint.authorized(client, origin, token):
                    raise _SPlayerRequestError(401, 'invalid-pairing')
                if path == '/ai-relay/poll':
                    from urllib.parse import parse_qs
                    try:
                        values = parse_qs(self.path.partition('?')[2], keep_blank_values=True, max_num_fields=3)
                        ids, waits = values.get('id', []), values.get('wait', ['0'])
                        if len(ids) != 1 or len(waits) != 1 or not re.fullmatch(r'(?:[0-9]|1[0-5])', waits[0]):
                            raise ValueError
                    except ValueError:
                        raise _SPlayerRequestError(400, 'invalid-relay-query') from None
                    job_token = self._single_header('X-Limbus-Relay-Token')
                    self._write_json(200, endpoint._ai_relay.poll(ids[0], origin, job_token, int(waits[0])))
                    return
                if path == '/ai-command/poll':
                    from urllib.parse import parse_qs
                    try:
                        values = parse_qs(self.path.partition('?')[2], keep_blank_values=True, max_num_fields=4)
                        waits = values.get('wait', ['0'])
                        if len(waits) != 1 or not re.fullmatch(r'(?:[0-9]|1[0-5])', waits[0]):
                            raise ValueError('invalid wait')
                    except ValueError as exc:
                        raise _SPlayerRequestError(400, 'invalid-command-wait') from exc
                    self._write_json(200, endpoint.poll_ai_command(client, origin, token, int(waits[0])))
                    return
                payload = _splayer_status_payload(bridge)
                payload.update(protocol=_SPLAYER_BRIDGE_PROTOCOL, client=client)
                self._write_json(200, payload)
            except _SPlayerRequestError as exc:
                self._error(exc)

        def _read_json_body(self, limit):
            if self.headers.get_all('Transfer-Encoding'):
                raise _SPlayerRequestError(400, 'unsupported-transfer-encoding')
            length = self._single_header('Content-Length')
            if not re.fullmatch(r'[0-9]+', length) or not length.strip('0'):
                raise _SPlayerRequestError(400, 'invalid-content-length')
            length = length.lstrip('0')
            if len(length) > len(str(limit)) or int(length) > limit:
                raise _SPlayerRequestError(413, 'body-too-large')
            if self.headers.get_content_type() != 'application/json':
                raise _SPlayerRequestError(415, 'json-required')
            remaining = int(length)
            chunks = []
            deadline = time.monotonic() + _SPLAYER_REQUEST_TIMEOUT
            try:
                while remaining:
                    timeout = deadline - time.monotonic()
                    if timeout <= 0:
                        raise TimeoutError
                    self.connection.settimeout(timeout)
                    chunk = self.rfile.read1(remaining)
                    if not chunk:
                        raise _SPlayerRequestError(400, 'incomplete-body')
                    chunks.append(chunk)
                    remaining -= len(chunk)
            except TimeoutError as exc:
                raise _SPlayerRequestError(408, 'body-timeout') from exc
            except OSError as exc:
                raise _SPlayerRequestError(400, 'body-read-failed') from exc
            finally:
                self.connection.settimeout(_SPLAYER_REQUEST_TIMEOUT)
            try:
                result = json.loads(b''.join(chunks).decode('utf-8'))
            except (ValueError, RecursionError) as exc:
                raise _SPlayerRequestError(400, 'invalid-json') from exc
            if not isinstance(result, dict):
                raise _SPlayerRequestError(400, 'object-required')
            return result

        def do_POST(self):
            try:
                origin = self._check_source()
                path = self._path_only()
                if path not in ('/notify', '/push-lyrics', '/push-ai-lyrics', '/push-ai-review', '/save-ai-lyric',
                                '/ai-command/result', '/ai-relay/start', '/ai-relay/cancel'):
                    raise _SPlayerRequestError(404, 'not-found')
                client, token = self._credentials()
                if not endpoint.authorized(client, origin, token):
                    raise _SPlayerRequestError(401, 'invalid-pairing')
                limit = {'/ai-command/result': 16384, '/notify': 65536,
                         '/ai-relay/start': 524288, '/ai-relay/cancel': 4096}.get(path, 262144)
                payload = self._read_json_body(limit)
                if path == '/ai-relay/start':
                    self._write_json(200, endpoint._ai_relay.start(origin, payload))
                    return
                if path == '/ai-relay/cancel':
                    job_token = self._single_header('X-Limbus-Relay-Token')
                    self._write_json(200, endpoint._ai_relay.cancel(
                        payload.get('id'), origin, job_token, ack=payload.get('ack') is True))
                    return
                if path == '/ai-command/result':
                    self._write_json(200, endpoint.report_ai_command(client, origin, token, payload))
                    return
                if path == '/push-ai-lyrics':
                    result = bridge._apply_ai_lyric_push(endpoint, client, origin, token, payload)
                elif path == '/push-ai-review':
                    result = bridge._apply_ai_review_push(endpoint, client, origin, token, payload)
                elif path == '/save-ai-lyric':
                    result = bridge._apply_ai_lyric_save(endpoint, client, origin, token, payload)
                else:
                    result = bridge._apply_plugin_event(endpoint, client, origin, token,
                                                        payload, push=path == '/push-lyrics')
                self._write_json(200, result)
            except _SPlayerRequestError as exc:
                self._error(exc)
            except Exception as exc:
                log('SPlayer插件请求失败', exc=exc)
                self._error(_SPlayerRequestError(500, 'bridge-operation-failed'))

    return _SPlayerStatusHandler


class _SPlayerStatusServer(object):
    """Tiny loopback JSON server for the SPlayer-Next local plugin.

    Startup failures are logged and reported, never raised into the host app.
    """

    def __init__(self, bridge, port):
        self._bridge = bridge
        self._port = _splayer_as_port(port, SPLAYER_BRIDGE_DEFAULT_PORT)
        self._lock = threading.RLock()
        self._httpd = None
        self._thread = None
        self._last_error = ''
        self._pairings = {}
        self._legacy_pairing = None
        self._ai_command_changed = threading.Condition(self._lock)
        self._ai_command = None
        self._ai_command_revision = 0
        self._ai_last_plugin_seen = None
        self._ai_command_waiters = set()
        self._ai_relay = _SPlayerAiRelay()

    @property
    def port(self):
        return self._port

    def _expire_ai_command(self, now):
        command = self._ai_command
        if not command or command['status'] not in ('pending', 'claimed', 'running') or now < command['expires_at']:
            return
        if command['status'] == 'claimed' and now < command['pending_until']:
            command.update(status='pending', expires_at=command['pending_until'], claim_token='', origin=None)
        else:
            command.update(status='error', ok=False, message='AI 请求已过期，请重试。')
        self._ai_command_revision += 1
        self._ai_command_changed.notify_all()

    def _ai_command_is_online(self, now):
        return (self._httpd is not None and self._ai_last_plugin_seen is not None
                and now - self._ai_last_plugin_seen <= 30)

    def ai_command_status(self):
        with self._ai_command_changed:
            now = time.monotonic()
            self._expire_ai_command(now)
            command = self._ai_command
            public = {key: value for key, value in (command or {}).items()
                      if key not in ('origin', 'claim_token', 'pending_until', 'expires_at')}
            if public and command['status'] in ('pending', 'claimed', 'running'):
                public['remainingMs'] = self._ai_command_remaining(command, now)
            return {'online': self._ai_command_is_online(now), 'revision': self._ai_command_revision,
                    'command': public or None}

    def request_ai_command(self, action, force_refresh):
        with self._ai_command_changed:
            now = time.monotonic()
            self._expire_ai_command(now)
            if not self._ai_command_is_online(now):
                return {'ok': False, 'message': 'AI 插件离线。请确认 SPlayer-Next 与提词器直连已开启。'}
            if self._ai_command and self._ai_command['status'] in ('pending', 'claimed', 'running'):
                return {'ok': False, 'message': '已有 AI 请求正在处理。'}
            self._ai_command = {'id': uuid.uuid4().hex, 'action': action, 'forceRefresh': bool(force_refresh),
                                'status': 'pending', 'created_at': now, 'expires_at': now + 60,
                                'pending_until': now + 60, 'origin': None, 'claim_token': '',
                                'trackTitle': '', 'message': ''}
            self._ai_command_revision += 1
            self._ai_command_changed.notify_all()
            return {'ok': True, 'id': self._ai_command['id']}

    def poll_ai_command(self, client, origin, token, wait):
        with self._ai_command_changed:
            if not self.authorized(client, origin, token):
                raise _SPlayerRequestError(401, 'invalid-pairing')
            server, owner = self._httpd, (client, origin)
            self._pairings[owner]['authenticated'] = True
            self._ai_last_plugin_seen = time.monotonic()
            deadline = self._ai_last_plugin_seen + wait
            if owner in self._ai_command_waiters or len(self._ai_command_waiters) >= 4:
                return {'ok': True, 'command': None}
            self._ai_command_waiters.add(owner)
            try:
                while self._httpd is server:
                    if not self.authorized(client, origin, token):
                        raise _SPlayerRequestError(401, 'invalid-pairing')
                    now = time.monotonic()
                    self._expire_ai_command(now)
                    command = self._ai_command
                    if command and command['status'] == 'pending':
                        command.update(status='claimed', expires_at=now + 10, origin=origin,
                                       claim_token=secrets.token_urlsafe(32))
                        self._ai_command_revision += 1
                        delivery = {key: command[key] for key in ('id', 'action', 'forceRefresh')}
                        return {'ok': True, 'command': dict(delivery, claimToken=command['claim_token'])}
                    if now >= deadline:
                        self._ai_last_plugin_seen = now
                        break
                    wake_at = min(deadline, command['expires_at']) if command and command['status'] == 'claimed' else deadline
                    self._ai_command_changed.wait(wake_at - now)
            finally:
                self._ai_command_waiters.discard(owner)
            return {'ok': True, 'command': None}

    def _ai_command_remaining(self, command, now):
        return max(0, int((command['expires_at'] - now) * 1000))

    def _matches_ai_command(self, request_id, action, origin, claim_token):
        command = self._ai_command
        return (command is not None and command['id'] == request_id and command['action'] == action
                and command['origin'] == origin and isinstance(claim_token, str)
                and len(claim_token) == 43 and claim_token.isascii()
                and hmac.compare_digest(command['claim_token'], claim_token))

    def check_ai_command_push(self, payload, action, client, origin, token):
        if payload.get('requestId') is None:
            return
        with self._ai_command_changed:
            if not self.authorized(client, origin, token):
                raise _SPlayerRequestError(401, 'invalid-pairing')
            self._expire_ai_command(time.monotonic())
            if (not self._matches_ai_command(payload['requestId'], action, origin, payload.get('claimToken'))
                    or self._ai_command['status'] != 'running'):
                raise _SPlayerRequestError(409, 'stale-ai-command')

    def complete_ai_command_push(self, payload, action, origin, record_id, title, message):
        if payload.get('requestId') is None:
            return
        with self._ai_command_changed:
            self._expire_ai_command(time.monotonic())
            if (self._matches_ai_command(payload['requestId'], action, origin, payload.get('claimToken'))
                    and self._ai_command['status'] == 'running'):
                self._ai_command.update(status='done', ok=True, recordId=record_id,
                                        trackTitle=title, message=message)
                self._ai_command_revision += 1

    def report_ai_command(self, client, origin, token, payload):
        phase = payload.get('status')
        message, title = payload.get('message', ''), payload.get('trackTitle', '')
        if (not isinstance(payload.get('id'), str) or not re.fullmatch(r'[a-f0-9]{32}', payload['id'])
                or payload.get('action') not in ('generate_review', 'translate_lyric')
                or phase not in ('running', 'done', 'error') or payload.get('ok') is not (phase != 'error')
                or not isinstance(message, str) or len(message) > 1000
                or not isinstance(title, str) or len(title) > 512
                or any(0xd800 <= ord(char) <= 0xdfff for char in message + title)):
            raise _SPlayerRequestError(400, 'invalid-ai-command-result')
        with self._ai_command_changed:
            if not self.authorized(client, origin, token):
                raise _SPlayerRequestError(401, 'invalid-pairing')
            now = time.monotonic()
            self._expire_ai_command(now)
            if not self._matches_ai_command(payload['id'], payload['action'], origin, payload.get('claimToken')):
                return {'ok': True, 'accepted': False}
            command = self._ai_command
            previous = command['status']
            if previous == 'claimed' and phase == 'running':
                seconds = payload.get('timeoutSec')
                seconds = seconds if type(seconds) is int and 15 <= seconds <= 600 else 60
                duration = (max(120.0, seconds + 30.0) if command['action'] == 'generate_review'
                            else max(240.0, min(1800.0, seconds * 3.0 + 60.0)))
                command['expires_at'] = now + duration
            if ((previous == 'claimed' and phase in ('running', 'error'))
                    or (previous == 'running' and phase in ('running', 'error', 'done'))
                    or (previous == 'done' and phase == 'done')):
                command.update(status=phase, ok=payload['ok'], message=message or command['message'],
                               trackTitle=title or command['trackTitle'])
                self._ai_command_revision += 1
                return {'ok': True, 'accepted': True, 'remainingMs': self._ai_command_remaining(command, now)}
            return {'ok': True, 'accepted': False}

    def pair(self, client, origin, token=''):
        with self._lock:
            if self._httpd is None:
                raise _SPlayerRequestError(503, 'bridge-unavailable')
            key = (client, origin)
            record = self._pairings.get(key)
            if record is not None:
                if self.authorized(client, origin, token):
                    record['authenticated'] = True
                    return record['token']
                if token or record['authenticated']:
                    raise _SPlayerRequestError(401, 'invalid-pairing')
                # Recover a lost handshake response without returning its token.
                del self._pairings[key]
            record = {'token': secrets.token_urlsafe(32), 'authenticated': False,
                      'track_event': None, 'lyric_event': None}
            self._pairings[key] = record
            if len(self._pairings) > 4:
                oldest = next(session for session in self._pairings if session != self._legacy_pairing)
                del self._pairings[oldest]
            return record['token']

    def authorized(self, client, origin, token):
        with self._lock:
            key = (client, origin)
            record = self._pairings.get(key)
            if (self._httpd is None or record is None or not isinstance(token, str)
                    or not token.isascii() or not hmac.compare_digest(token, record['token'])):
                return False
            self._pairings[key] = self._pairings.pop(key)
            return True

    def is_alive(self):
        try:
            with self._lock:
                thread = self._thread
                return bool(thread is not None and thread.is_alive())
        except Exception:
            return False

    def start(self):
        with self._lock:
            if self._httpd is not None:
                return True
            httpd = None
            try:
                handler = _make_splayer_status_handler(self)
                httpd = _SPlayerStatusHTTPServer(('127.0.0.1', self._port), handler)
                httpd.daemon_threads = True
                thread = threading.Thread(
                    target=httpd.serve_forever,
                    kwargs={'poll_interval': 0.2},
                    name='LimbusLyric-H96-SPlayerStatus',
                    daemon=True)
            except Exception as exc:
                self._last_error = '%s: %s' % (type(exc).__name__, exc)
                if httpd is not None:
                    try:
                        httpd.server_close()
                    except Exception:
                        pass
                log('SPlayer状态服务未启动', detail=(
                    'listen=127.0.0.1:%d | reason=%s | impact=none') % (
                    self._port, self._last_error))
                return False
            self._httpd = httpd
            self._thread = thread
            self._ai_relay.open()
            try:
                thread.start()
            except Exception as exc:
                self._httpd = None
                self._thread = None
                self._ai_relay.close()
                self._last_error = '%s: %s' % (type(exc).__name__, exc)
                try:
                    httpd.server_close()
                except Exception:
                    pass
                log('SPlayer状态服务线程启动失败', detail='port=%d' % self._port, exc=exc)
                return False
            log('SPlayer状态服务已启动', detail=(
                'listen=127.0.0.1:%d | endpoints=/ping,/status,/notify,/push-lyrics,/push-ai-lyrics,/push-ai-review,/save-ai-lyric,/ai-command/poll,/ai-command/result,/ai-relay/start,/ai-relay/poll,/ai-relay/cancel') % self._port)
            return True

    def stop(self, wait=True):
        with self._lock:
            httpd = self._httpd
            thread = self._thread
            self._httpd = None
            self._thread = None
            self._pairings.clear()
            self._legacy_pairing = None
            self._ai_command = None
            self._ai_command_revision += 1
            self._ai_last_plugin_seen = None
            self._ai_command_changed.notify_all()
            self._ai_relay.close()
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:
                pass
            try:
                httpd.server_close()
            except Exception:
                pass
        if (wait and thread is not None
                and thread is not threading.current_thread()):
            try:
                thread.join(0.3)
            except Exception:
                pass


class SPlayerDirectBridge(object):
    """Lazy daemon bridge for SPlayer-Next's localhost HTTP API.

    The class is intentionally independent from Qt and from the host's
    ``requests`` pool: it can be unit tested with a fake session object.
    """

    def __init__(self, cfg=None, session=None):
        self._lock = threading.RLock()
        self._http_lock = threading.RLock()
        self._session = session
        self._session_owner = session is None
        self._cfg_override = dict(cfg) if isinstance(cfg, dict) else None
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread = None
        self._online = False
        self._state = 'offline'
        self._playing = False
        self._position_ms = 0
        self._duration_ms = 0
        self._speed = 1.0
        self._lyric_offset_ms = 0
        self._anchor_mono_ms = 0.0
        self._title = ''
        self._artist = ''
        self._track_id = ''
        self._track_id_raw = ''
        self._track_id_synthetic = False
        self._album = ''
        self._cover_url = ''
        self._track_path = ''
        self._track_source = ''
        self._lyric_line_count = 0
        self._lyric_available = False
        self._lyric_empty = False
        # 1.18.0: bumped whenever the cached lyric text changes (poll or push).
        self._lyric_revision = 0
        self._ai_trans_overlay = None
        self._lyric_sig = ''
        self._lyric_attempt_mono = 0.0
        self._metadata_mono = 0.0
        self._updated_at = 0.0
        self._failures = 0
        self._last_error = ''
        self._bridge_port = SPLAYER_BRIDGE_DEFAULT_PORT
        self._status_server = None
        self._lifecycle = 'stopped'
        self._generation = 0
        self._lyric_write_epoch = 0
        self._status_fail_at = 0.0
        self._status_fail_port = None
        self._host = SPLAYER_DEFAULT_HOST
        self._port = SPLAYER_DEFAULT_PORT
        if self._cfg_override is not None:
            initial = _splayer_coerce_cfg(self._cfg_override)
            self._host = str(initial.get('host') or SPLAYER_DEFAULT_HOST).strip()
            self._port = _splayer_as_port(initial.get('port'), SPLAYER_DEFAULT_PORT)
            self._bridge_port = _splayer_as_port(
                initial.get('bridge_port'), SPLAYER_BRIDGE_DEFAULT_PORT)
        self._base_url = 'http://%s:%d' % (self._host, self._port)
        self._lyric = None
        self._lyric_track = ''
        self._lyric_attempted = ''
        self._fetching = False
        self._online_logged = False
        self._last_transport_log = 0.0
        self._timeout = _SPLAYER_TIMEOUT

    # -- configuration -----------------------------------------------------------------
    def _config_snapshot(self):
        if self._cfg_override is not None:
            cfg = _splayer_coerce_cfg(self._cfg_override)
            # An explicitly supplied config must not silently point at a different
            # port discovered on the developer's machine unless it asked for that.
            if 'auto_discover' not in self._cfg_override:
                cfg['auto_discover'] = False
            return cfg
        return splayer_direct_cfg(peek=True)

    def _update_endpoint(self, cfg, generation):
        host = str(cfg.get('host') or SPLAYER_DEFAULT_HOST).strip()
        if host.lower().startswith('http://'):
            host = host[7:].split('/', 1)[0]
        if ':' in host and not host.startswith('['):
            host = '[%s]' % host
        port = _splayer_as_port(cfg.get('port'), SPLAYER_DEFAULT_PORT)
        if cfg.get('auto_discover'):
            discovered = _splayer_discover_port()
            if discovered:
                port = discovered
        base_url = 'http://%s:%d' % (host, port)
        with self._lock:
            if generation != self._generation:
                return None
            self._host = host
            self._port = port
            self._base_url = base_url
        return base_url

    # -- lifecycle ---------------------------------------------------------------------
    def start(self):
        with self._lock:
            cfg = self._config_snapshot()
            if self._lifecycle == 'stopping' or not cfg.get('enabled'):
                return False
            if self._thread is None or not self._thread.is_alive():
                self._generation += 1
                self._stop_event = threading.Event()
                self._wake_event = threading.Event()
                thread = threading.Thread(
                    target=self._run, args=(self._generation, self._stop_event, self._wake_event),
                    name='LimbusLyric-H96-SPlayerDirect', daemon=True)
                self._thread = thread
                try:
                    thread.start()
                except Exception as exc:
                    self._thread = None
                    self._lifecycle = 'stopped'
                    log('SPlayer直连线程启动失败', exc=exc)
                    return False
            self._lifecycle = 'running'
            generation = self._generation
        try:
            self._ensure_status_server(generation=generation)
        except Exception as exc:
            log('SPlayer状态服务启动失败', exc=exc)
        with self._lock:
            return self._lifecycle == 'running' and generation == self._generation

    def ensure_started(self):
        return self.start()

    def _ensure_status_server(self, cfg=None, *, generation=None):
        """Retarget the listener only while this generation still owns the bridge."""
        with self._lock:
            if (self._lifecycle != 'running' or
                    (generation is not None and generation != self._generation)):
                return False
            if not isinstance(cfg, dict):
                cfg = self._config_snapshot()
            if not cfg.get('enabled'):
                return False
            port = _splayer_as_port(cfg.get('bridge_port'), SPLAYER_BRIDGE_DEFAULT_PORT)
            server = self._status_server
            if server is not None and server.is_alive() and server.port == port:
                return True
            now = time.monotonic()
            if (self._status_fail_port == port
                    and now - self._status_fail_at < _SPLAYER_STATUS_RETRY_SEC):
                return False
            if server is not None and not server.is_alive() and server.port == port:
                server.stop(wait=False)
                self._status_server = server = None
            candidate = _SPlayerStatusServer(self, port)
            if not candidate.start():
                self._status_fail_port = port
                self._status_fail_at = now
                return False
            self._status_server = candidate
            self._bridge_port = port
            self._status_fail_port = None
            self._status_fail_at = 0.0
        if server is not None:
            server.stop(wait=False)
        return True

    def stop(self, wait=True):
        with self._lock:
            if self._lifecycle == 'stopping':
                return
            self._lifecycle = 'stopping'
            self._generation += 1
            generation = self._generation
            thread, self._thread = self._thread, None
            server, self._status_server = self._status_server, None
            self._stop_event.set()
            self._wake_event.set()
            self._status_fail_port = None
            self._status_fail_at = 0.0
            self._online = False
            self._cover_url = ''
            self._state = 'offline'
            self._playing = False
            self._fetching = False
        try:
            if server is not None:
                server.stop(wait=wait)
            if wait and thread is not None and thread is not threading.current_thread():
                thread.join(0.2)
        finally:
            with self._lock:
                if self._generation == generation:
                    self._lifecycle = 'stopped'

    def _poll_wait(self, timeout, wake_event=None):
        """Interruptible sleep used by the polling loop.

        ``/notify`` sets the wake event, so the next poll runs immediately; a
        stop also sets it to release the loop without waiting out the interval.
        """
        event = wake_event if wake_event is not None else self._wake_event
        try:
            seconds = max(0.0, float(timeout or 0.0))
        except Exception:
            seconds = _SPLAYER_OFFLINE_INTERVAL
        try:
            event.wait(seconds)
        except Exception:
            try:
                time.sleep(seconds)
            except Exception:
                pass
        finally:
            try:
                event.clear()
            except Exception:
                pass

    def notify(self, event=''):
        """Wake the worker and invalidate stale lyric polling on a lyric-only change."""
        with self._lock:
            if str(event or '').strip().lower() == 'lyricchange':
                self._lyric_write_epoch += 1
                self._lyric = None
                self._lyric_track = ''
                self._lyric_attempted = ''
                self._lyric_empty = False
                self._lyric_attempt_mono = 0.0
            self._wake_event.set()
        return True

    def _apply_plugin_event(self, endpoint, client, origin, token, payload, *, push):
        event = payload.get('event')
        sequence = payload.get('sequence')
        key = payload.get('trackKey')
        if (not isinstance(event, str) or event not in _SPLAYER_EVENTS
                or type(sequence) is not int or not 0 < sequence <= 2**53 - 1
                or not isinstance(key, str) or len(key) > 2048):
            raise _SPlayerRequestError(400, 'invalid-event')
        if push and (event != 'lyricChange' or not key
                     or _splayer_plugin_track_key(payload.get('track')) != key
                     or not isinstance(payload.get('lines'), list) or not payload['lines']):
            raise _SPlayerRequestError(400, 'invalid-lyric-payload')
        with self._lock, endpoint._lock:
            if self._lifecycle != 'running' or self._status_server is not endpoint:
                raise _SPlayerRequestError(503, 'bridge-unavailable')
            if not endpoint.authorized(client, origin, token):
                raise _SPlayerRequestError(401, 'invalid-pairing')
            pairing_key = (client, origin)
            pairing = endpoint._pairings[pairing_key]
            pairing['authenticated'] = True
            track_event = pairing['track_event']
            lyric_event = pairing['lyric_event']
            if event == 'trackChange':
                if track_event == (sequence, key):
                    return {'ok': True, 'sequence': sequence}
                if ((track_event and sequence <= track_event[0])
                        or (lyric_event and sequence <= lyric_event[0])):
                    raise _SPlayerRequestError(409, 'stale-event')
                if not self.notify(event):
                    raise _SPlayerRequestError(500, 'notification-failed')
                pairing['track_event'] = (sequence, key)
                endpoint._legacy_pairing = pairing_key
                return {'ok': True, 'sequence': sequence}

            if event == 'lyricChange':
                if track_event:
                    if sequence <= track_event[0]:
                        raise _SPlayerRequestError(409, 'stale-event')
                    if key != track_event[1]:
                        self._wake_event.set()
                        raise _SPlayerRequestError(409, 'track-not-current')
                if lyric_event and sequence <= lyric_event[0]:
                    if (sequence, key, push) == lyric_event[:3]:
                        return lyric_event[3]
                    raise _SPlayerRequestError(409, 'stale-event')
                current = _splayer_plugin_track_key({
                    'id': self._track_id_raw, 'path': self._track_path,
                })
                if key and (not self._online or current != key):
                    self._wake_event.set()
                    raise _SPlayerRequestError(409, 'track-not-current')
                if push:
                    result = self.ingest_pushed_lyrics(payload)
                    if not isinstance(result, dict) or result.get('ok') is not True:
                        raise _SPlayerRequestError(422, 'lyric-ingest-failed')
                else:
                    if not self.notify(event):
                        raise _SPlayerRequestError(500, 'notification-failed')
                    result = {'ok': True}
                result = dict(result, sequence=sequence)
                pairing['lyric_event'] = (sequence, key, push, result)
                endpoint._legacy_pairing = pairing_key
                return result

            if not self.notify(event):
                raise _SPlayerRequestError(500, 'notification-failed')
            return {'ok': True, 'sequence': sequence}

    def _apply_ai_review_push(self, endpoint, client, origin, token, payload):
        if not _splayer_ai_review_content_is_valid(payload):
            raise _SPlayerRequestError(400, 'invalid-review-payload')
        with self._lock, endpoint._lock:
            if self._lifecycle != 'running' or self._status_server is not endpoint:
                raise _SPlayerRequestError(503, 'bridge-unavailable')
            if not endpoint.authorized(client, origin, token):
                raise _SPlayerRequestError(401, 'invalid-pairing')
            endpoint._pairings[(client, origin)]['authenticated'] = True
            endpoint.check_ai_command_push(payload, 'generate_review', client, origin, token)
        # History writes can be slow. Once accepted, commit outside the playback locks.
        def check_commit():
            endpoint.check_ai_command_push(payload, 'generate_review', client, origin, token)

        result = splayer_ai_review_add(payload, before_commit=check_commit)
        if not result['ok']:
            reason = result['reason']
            status = {'invalid-review-payload': 400, 'stale-ai-review': 409}.get(reason, 500)
            raise _SPlayerRequestError(status, reason)
        record = result['record']
        endpoint.complete_ai_command_push(payload, 'generate_review', origin,
                                          record['id'], record['title'], '已生成最新乐评')
        return {'ok': True, 'id': result['record']['id'], 'revision': result['revision'], 'count': result['count']}

    def _apply_ai_lyric_save(self, endpoint, client, origin, token, payload):
        if not isinstance(payload.get('lines'), list) or not payload['lines']:
            raise _SPlayerRequestError(400, 'invalid-lyric-payload')
        try:
            _splayer_ai_lyric_track(payload)
        except ValueError as exc:
            raise _SPlayerRequestError(400, 'invalid-lyric-payload') from exc
        with self._lock, endpoint._lock:
            if self._lifecycle != 'running' or self._status_server is not endpoint:
                raise _SPlayerRequestError(503, 'bridge-unavailable')
            if not endpoint.authorized(client, origin, token):
                raise _SPlayerRequestError(401, 'invalid-pairing')
            endpoint._pairings[(client, origin)]['authenticated'] = True
            endpoint.check_ai_command_push(payload, 'translate_lyric', client, origin, token)
        if payload.get('automatic') is True and not _splayer_ai_lyric_auto_save_enabled():
            return {'ok': False, 'reason': 'auto-save-disabled'}
        def check_commit():
            endpoint.check_ai_command_push(payload, 'translate_lyric', client, origin, token)

        result = splayer_save_ai_lyric_to_player(payload, before_commit=check_commit)
        if not result['ok']:
            reason = result['reason']
            raise _SPlayerRequestError(400 if reason == 'invalid-lyric-payload' else 500, reason)
        record = result['record']
        message = '已写入播放器歌词库' if result['mode'] == 'repo' else '已保存至暂存目录'
        endpoint.complete_ai_command_push(payload, 'translate_lyric', origin,
                                          record['id'], record['title'], message)
        return result

    def _apply_ai_lyric_push(self, endpoint, client, origin, token, payload):
        key = payload.get('trackKey')
        lines = payload.get('lines')
        if (not isinstance(key, str) or not key or len(key) > 2048
                or _splayer_plugin_track_key(payload.get('track')) != key
                or not isinstance(lines, list) or not lines):
            raise _SPlayerRequestError(400, 'invalid-lyric-payload')
        with self._lock, endpoint._lock:
            if self._lifecycle != 'running' or self._status_server is not endpoint:
                raise _SPlayerRequestError(503, 'bridge-unavailable')
            if not endpoint.authorized(client, origin, token):
                raise _SPlayerRequestError(401, 'invalid-pairing')
            current = _splayer_plugin_track_key({
                'id': self._track_id_raw, 'path': self._track_path,
            })
            if not self._online or current != key:
                self._wake_event.set()
                raise _SPlayerRequestError(409, 'track-not-current')
            endpoint._pairings[(client, origin)]['authenticated'] = True
            previous_revision = self._lyric_revision
            try:
                result = self.ingest_pushed_lyrics(payload, from_ai=True)
            except Exception as exc:
                log('SPlayer AI歌词入库失败', exc=exc)
                raise _SPlayerRequestError(422, 'lyric-ingest-failed') from exc
            if not isinstance(result, dict) or result.get('ok') is not True:
                raise _SPlayerRequestError(422, 'lyric-ingest-failed')
            # The regular ingest signature can coincide for translations of equal length.
            if self._lyric_revision == previous_revision:
                self._lyric_revision += 1
            response = dict(result, revision=self._lyric_revision)
        if payload.get('saveToPlayer') is True and _splayer_ai_lyric_auto_save_enabled():
            response['saved'] = splayer_save_ai_lyric_to_player(payload)
        return response

    def _merge_ai_translation(self, track_key, main_lyric, trans_lyric, *, from_ai=False):
        """Resolve the overlay while holding the bridge lock."""
        if not track_key or (trans_lyric and not from_ai):
            self._ai_trans_overlay = None
            return trans_lyric
        if not (trans_lyric or self._ai_trans_overlay):
            return trans_lyric

        import hashlib
        import unicodedata

        rows = [(ms, unicodedata.normalize('NFC', ' '.join(body.split())))
                for ms, _tag, body in _splayer_lrc_entries(main_lyric)]
        signature = hashlib.sha256(json.dumps(rows, separators=(',', ':')).encode('ascii')).hexdigest()
        if trans_lyric:
            self._ai_trans_overlay = (track_key, signature, trans_lyric)
        elif self._ai_trans_overlay and self._ai_trans_overlay[:2] == (track_key, signature):
            return self._ai_trans_overlay[2]
        else:
            self._ai_trans_overlay = None
        return trans_lyric

    def ingest_pushed_lyrics(self, payload, *, from_ai=False):
        """1.18.0: accept a lyric the user selected inside SPlayer-Next.

        The local plugin posts the raw ``lyricChange`` rows (plus the current
        ``track``/``lyricOffsetMs``) to ``POST /push-lyrics``.  Formatting reuses
        the exact ``/api/lyrics`` path, so word timing, translations and the
        语气词/和声 switch behave identically.  The lyric is installed and the
        revision is bumped immediately; waking the poll thread then refreshes the
        playback anchor without waiting for the next interval.
        """
        result = {'ok': False, 'lines': 0}
        if not isinstance(payload, dict):
            return result
        rows = payload.get('lines')
        if isinstance(rows, str):
            text = rows.strip()
            if text.startswith('[') or text.startswith('{'):
                try:
                    rows = json.loads(text)
                except Exception:
                    rows = []
            else:
                rows = []
        if not isinstance(rows, list):
            rows = []
        track = payload.get('track') if isinstance(payload.get('track'), dict) else {}
        try:
            main_lyric, trans_lyric, duration_sec, word_timed = splayer_format_lyrics({
                'lyric': rows,
                'track': track,
                'lyricOffsetMs': payload.get('lyricOffsetMs', 0),
            })
        except Exception as exc:
            self._set_error(exc)
            log('SPlayer直推歌词解析失败', exc=exc)
            return result
        if not str(main_lyric or '').strip():
            return result
        artists = track.get('artists') if isinstance(track.get('artists'), list) else []
        names = []
        for artist in artists:
            if isinstance(artist, dict):
                name = str(artist.get('name') or artist.get('title') or '').strip()
            else:
                name = str(artist or '').strip()
            if name:
                names.append(name)
        pushed_title = str(track.get('title') or track.get('name') or '').strip()
        pushed_artist = ' / '.join(names)
        pushed_id = str(track.get('id') or '').strip()
        line_count = len([line for line in str(main_lyric).splitlines() if line.strip()])
        with self._lock:
            # Fill only the metadata the bridge does not know yet; the poll loop
            # keeps authoritative ownership of the clock/endpoint fields.
            if pushed_title and not self._title:
                self._title = pushed_title
            if pushed_artist and not self._artist:
                self._artist = pushed_artist
            if pushed_id and not self._track_id:
                self._track_id = pushed_id
            try:
                offset = int(round(_splayer_number(
                    payload.get('lyricOffsetMs'), 0) or 0))
            except Exception:
                offset = 0
            if 'lyricOffsetMs' in payload:
                self._lyric_offset_ms = offset
            key = _splayer_plugin_track_key(track) or _splayer_plugin_track_key({
                'id': self._track_id_raw, 'path': self._track_path,
            })
            trans_lyric = self._merge_ai_translation(key, main_lyric, trans_lyric, from_ai=from_ai)
            self._lyric_write_epoch += 1
            self._lyric = (str(main_lyric), str(trans_lyric or ''),
                           float(duration_sec or 0.0), bool(word_timed))
            self._lyric_empty = False
            self._lyric_available = True
            self._lyric_line_count = line_count
            self._lyric_track = str(self._track_id or '')
            self._lyric_attempted = str(self._track_id or '')
            self._lyric_attempt_mono = time.monotonic()
            sig = '%s|%d|%d|%s' % (
                self._lyric_track, len(main_lyric), len(trans_lyric or ''),
                str(main_lyric)[:64])
            if sig != getattr(self, '_lyric_sig', ''):
                self._lyric_sig = sig
                self._lyric_revision = int(getattr(self, '_lyric_revision', 0) or 0) + 1
            revision = int(self._lyric_revision or 0)
            wake = self._wake_event
            cache_track = (pushed_title or self._title, pushed_artist or self._artist,
                           pushed_id or self._track_id)
        _evict_auto_lyric_cache_for_track(_get_ext_panel(), *cache_track)
        try:
            wake.set()
        except Exception:
            pass
        result = {'ok': True, 'lines': line_count, 'revision': revision}
        log('SPlayer直推歌词已入库', detail=(
            'track=%s | title=%s | lines=%d | trans=%d | word_timed=%d | rev=%d') % (
            self._lyric_track or '-', str(self._title or '-')[:40], line_count,
            1 if trans_lyric else 0, 1 if word_timed else 0, revision))
        return result

    def is_online(self):
        with self._lock:
            return bool(self._online)

    # -- HTTP --------------------------------------------------------------------------
    def _ensure_session(self):
        with self._http_lock:
            if self._session is not None:
                return self._session
            requests_module = _G.get('requests')
            if requests_module is None or not hasattr(requests_module, 'Session'):
                try:
                    import requests as requests_module  # type: ignore
                except Exception:
                    requests_module = None
            if requests_module is None or not hasattr(requests_module, 'Session'):
                return None
            try:
                session = requests_module.Session()
                try:
                    session.trust_env = False
                except Exception:
                    pass
                try:
                    session.headers.update({'Accept': 'application/json'})
                except Exception:
                    pass
                self._session = session
                self._session_owner = True
            except Exception as exc:
                self._set_error(exc)
                self._session = None
            return self._session

    def close(self):
        with self._http_lock:
            session = self._session
            self._session = None
        if self._session_owner and session is not None:
            try:
                session.close()
            except Exception:
                pass

    def _set_error(self, exc):
        text = '%s: %s' % (type(exc).__name__, exc)
        with self._lock:
            self._last_error = text
        return text

    def _request_json(self, method, path):
        session = self._ensure_session()
        with self._lock:
            base_url = self._base_url
        url = base_url + path
        if session is None:
            try:
                import urllib.request
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                req = urllib.request.Request(
                    url,
                    data=(b'' if str(method).upper() == 'POST' else None),
                    headers={'Accept': 'application/json'},
                    method=str(method).upper(),
                )
                timeout_s = float(self._timeout[1] if isinstance(self._timeout, (tuple, list)) else self._timeout)
                with opener.open(req, timeout=timeout_s) as resp:
                    status = int(getattr(resp, 'status', 200) or 0)
                    if status < 200 or status >= 300:
                        return None
                    raw = resp.read()
                    if not raw:
                        return {} if str(method).upper() == 'POST' else None
                    payload = json.loads(raw.decode('utf-8', errors='replace'))
                    if isinstance(payload, (dict, list)):
                        return payload
                    return {} if str(method).upper() == 'POST' else None
            except Exception as exc:
                self._set_error(exc)
                return None
        try:
            with self._http_lock:
                if str(method).upper() == 'POST':
                    try:
                        response = session.post(url, timeout=self._timeout)
                    except TypeError:
                        response = session.post(url)
                else:
                    try:
                        response = session.get(url, timeout=self._timeout)
                    except TypeError:
                        response = session.get(url)
            status = int(getattr(response, 'status_code', 200) or 0)
            if status < 200 or status >= 300:
                return None
            try:
                payload = response.json()
            except Exception:
                # A 2xx POST may legitimately have an empty/non-JSON body; the
                # action already happened, so do not report it as a failure.
                return {} if str(method).upper() == 'POST' else None
            if isinstance(payload, (dict, list)):
                return payload
            return {} if str(method).upper() == 'POST' else None
        except Exception as exc:
            self._set_error(exc)
            return None

    # -- polling -----------------------------------------------------------------------
    def _interval(self):
        with self._lock:
            if not self._online:
                return _SPLAYER_OFFLINE_INTERVAL
            return _SPLAYER_PLAYING_INTERVAL if self._playing else _SPLAYER_PAUSED_INTERVAL

    def _valid_info(self, payload):
        if not isinstance(payload, dict):
            return False
        name = str(payload.get('name') or '')
        if name:
            return 'splayer' in name.lower()
        # Some builds omit the display name but still publish the API identity.
        return 'version' in payload and ('wsClients' in payload or 'api' in payload)

    def _note_failure(self, reason):
        demoted = False
        with self._lock:
            self._last_error = str(reason or 'request-failed')
            if not self._online:
                return
            self._failures = int(self._failures or 0) + 1
            if self._failures >= _SPLAYER_MAX_FAILURES:
                self._online = False
                self._cover_url = ''
                self._state = 'offline'
                self._playing = False
                self._failures = 0
                demoted = True
        if demoted:
            _SPLAYER_LOG['online'] = False
            log('SPlayer直连降级', detail='连续失败=%d | state=offline | fallback=MediaSessionSync'
                % _SPLAYER_MAX_FAILURES)

    def _mark_online(self, info):
        first = False
        with self._lock:
            if not self._online:
                first = True
            self._online = True
            self._failures = 0
            self._last_error = ''
            self._state = 'online'
            if first:
                # A reconnect must not serve the previous connection's track as a
                # paused clock while /api/now-playing has not answered yet.
                self._playing = False
                self._title = ''
                self._artist = ''
                self._track_id = ''
                self._track_id_raw = ''
                self._track_id_synthetic = False
                self._album = ''
                self._cover_url = ''
                self._track_path = ''
                self._track_source = ''
                self._ai_trans_overlay = None
                self._lyric = None
                self._lyric_track = ''
                self._lyric_attempted = ''
                self._lyric_line_count = 0
                self._lyric_available = False
                self._lyric_empty = False
                self._lyric_attempt_mono = 0.0
        if first and not _SPLAYER_LOG.get('online'):
            _SPLAYER_LOG['online'] = True
            log('SPlayer直连在线', detail='info=%s | base=%s' % (
                str((info or {}).get('name') or ''), self._base_url))
        if first:
            self._online_logged = True
            if self._cfg_override is None:
                _splayer_trigger_ai_plugin_autoinstall(reason='online')

    def _apply_now_playing(self, payload, generation=None):
        if not isinstance(payload, dict):
            return
        track = payload.get('track') if isinstance(payload.get('track'), dict) else {}
        artists = track.get('artists') if isinstance(track.get('artists'), list) else []
        names = []
        for artist in artists:
            if isinstance(artist, dict):
                name = str(artist.get('name') or artist.get('title') or '').strip()
            else:
                name = str(artist or '').strip()
            if name:
                names.append(name)
        artist_text = ' / '.join(names)
        title = str(track.get('title') or payload.get('title') or '').strip()
        # 1.16.0: keep the local file path and the source family so a fallback
        # lyric can be written back next to the imported audio file.
        track_path = ''
        for key in ('path', 'filePath', 'file_path', 'localPath'):
            value = track.get(key)
            if isinstance(value, str) and value.strip():
                track_path = value.strip()
                break
        if not track_path:
            value = payload.get('path')
            if isinstance(value, str) and value.strip():
                track_path = value.strip()
        track_source = ''
        raw_source = track.get('source')
        if raw_source is None:
            raw_source = payload.get('source')
        if isinstance(raw_source, dict):
            for key in ('type', 'id', 'name', 'provider'):
                value = raw_source.get(key)
                if isinstance(value, str) and value.strip():
                    track_source = value.strip()
                    break
        elif isinstance(raw_source, str):
            track_source = raw_source.strip()
        raw_track_id = str(track.get('id') or '').strip()
        track_id = raw_track_id
        duration_ms = _splayer_number(track.get('duration'), 0) or 0
        if not duration_ms:
            duration_ms = _splayer_number(payload.get('duration'), 0) or 0
        duration_ms = max(0, int(round(duration_ms)))
        position_ms = max(0, int(round(_splayer_number(payload.get('position'), 0) or 0)))
        speed = _splayer_number(payload.get('speed'), 1.0)
        if speed is None or speed <= 0:
            speed = 1.0
        offset = int(round(_splayer_number(payload.get('lyricOffsetMs'), 0) or 0))
        state = str(payload.get('state') or '').strip().lower()
        if state in ('playing', 'paused', 'stopped'):
            playing = state == 'playing'
        else:
            playing = bool(payload.get('playing'))
            state = 'playing' if playing else 'paused'
        line_count = int(_splayer_number(payload.get('lyricLineCount'), 0) or 0)
        lyric_available = _splayer_as_bool(payload.get('lyricAvailable'), line_count > 0)
        release = track.get('album') if isinstance(track.get('album'), dict) else {}
        album = str(release.get('name') or '').strip()
        cover_url = next((url.strip() for url in (
            release.get('cover'), release.get('picUrl'), track.get('cover'), track.get('picUrl'))
            if isinstance(url, str) and url.strip()), '')
        if not track_id:
            track_id = '|'.join((title, artist_text, str(duration_ms)))
        now_mono = time.monotonic() * 1000.0
        changed_track = False
        with self._lock:
            if generation is not None and generation != self._generation:
                return
            previous_id = self._track_id
            previous_title = self._title
            previous_artist = self._artist
            previous_line_count = int(self._lyric_line_count or 0)
            previous_avail = bool(self._lyric_available)
            changed_track = bool(track_id and track_id != previous_id)
            metadata_changed = (track_id != previous_id or title != previous_title
                                or artist_text != previous_artist)
            self._online = True
            self._failures = 0
            self._state = state
            self._playing = bool(playing)
            self._position_ms = position_ms
            self._duration_ms = duration_ms
            self._speed = float(speed)
            self._lyric_offset_ms = offset
            self._anchor_mono_ms = now_mono
            self._title = title
            self._artist = artist_text
            self._track_id = track_id
            if self._ai_trans_overlay and self._ai_trans_overlay[0] != _splayer_plugin_track_key({
                    'id': raw_track_id, 'path': track_path,
            }):
                self._ai_trans_overlay = None
            self._track_id_raw = raw_track_id
            self._track_id_synthetic = not bool(raw_track_id)
            self._album = album
            self._cover_url = cover_url
            self._track_path = track_path
            self._track_source = track_source
            self._lyric_line_count = max(0, line_count)
            self._lyric_available = bool(lyric_available)
            self._updated_at = time.time()
            if metadata_changed:
                self._metadata_mono = now_mono
            if changed_track:
                self._lyric_write_epoch += 1
                self._lyric = None
                self._lyric_sig = ''
                self._lyric_track = ''
                self._lyric_attempted = ''
                self._lyric_empty = False
                self._lyric_attempt_mono = 0.0
        # Probe ``/api/lyrics`` once per track even when SPlayer-Next reports no
        # lyric: only the actual response can establish the 1.16.0 empty marker
        # that releases the native provider chain.  A later lyric-available flag
        # may retry, throttled, instead of hammering an endpoint that stays empty.
        need_lyrics = False
        with self._lock:
            if generation is not None and generation != self._generation:
                return
            now_mono = time.monotonic()
            lyric_became_ready = bool(
                not changed_track
                and (
                    (self._lyric_line_count > 0 and self._lyric_line_count != previous_line_count)
                    or (self._lyric_available and not previous_avail)
                ))
            retry_empty = bool(
                self._lyric_empty
                and (self._lyric_available or self._lyric_line_count > 0)
                and (
                    lyric_became_ready
                    or now_mono - float(self._lyric_attempt_mono or 0.0)
                    >= _SPLAYER_FALLBACK_RETRY_SEC
                ))
            need_lyrics = bool(
                self._track_id and not self._fetching
                and (
                    lyric_became_ready
                    or (self._lyric is None and (self._lyric_attempted != self._track_id or retry_empty))
                ))
            if need_lyrics:
                self._lyric_attempted = self._track_id
                self._lyric_attempt_mono = now_mono
                self._fetching = True
                fetch_generation, lyric_epoch = self._generation, self._lyric_write_epoch
        if need_lyrics:
            threading.Thread(
                target=self._fetch_lyrics_worker, args=(track_id, fetch_generation, lyric_epoch),
                name='LimbusLyric-H96-SPlayerLyrics', daemon=True).start()

    def _fetch_lyrics_worker(self, track_id, generation, lyric_epoch):
        try:
            payload = self._request_json('GET', '/api/lyrics')
            if not isinstance(payload, dict):
                return
            returned_id = str(payload.get('trackId') or '').strip()
            with self._lock:
                current_id = self._track_id
                current_raw = self._track_id_raw
                synthetic = self._track_id_synthetic
            if track_id and current_id != track_id:
                return
            expected_id = current_raw or ('' if synthetic else current_id)
            if returned_id and expected_id and returned_id != expected_id:
                log('SPlayer直连歌词丢弃', detail='want=%s | got=%s | reason=track-changed'
                    % (expected_id, returned_id))
                return
            main_lyric, trans_lyric, duration_sec, word_timed = \
                splayer_format_lyrics(payload)
            if not str(main_lyric or '').strip():
                with self._lock:
                    if (generation == self._generation and lyric_epoch == self._lyric_write_epoch
                            and (not track_id or self._track_id == track_id)):
                        # Explicitly empty (not "still fetching"): the native
                        # multi-source chain may now take over this track.
                        self._ai_trans_overlay = None
                        self._lyric_empty = True
                        self._lyric = None
                        self._lyric_track = ''
                log('SPlayer直连歌词为空', detail='track=%s | lyricLineCount=%d' % (
                    track_id, self._lyric_line_count))
                return
            with self._lock:
                if (current_id != self._track_id or generation != self._generation
                        or lyric_epoch != self._lyric_write_epoch):
                    return
                if track_id and self._track_id != track_id:
                    return
                if self._duration_ms > 0:
                    duration_sec = round(float(self._duration_ms) / 1000.0, 3)
                key = _splayer_plugin_track_key({'id': self._track_id_raw, 'path': self._track_path})
                trans_lyric = self._merge_ai_translation(key, main_lyric, trans_lyric)
                self._lyric = (str(main_lyric), str(trans_lyric or ''),
                               float(duration_sec or 0.0), bool(word_timed))
                self._lyric_track = current_id
                self._lyric_empty = False
                sig = '%s|%d|%d|%s' % (
                    current_id, len(main_lyric), len(trans_lyric or ''),
                    str(main_lyric)[:64])
                if sig != getattr(self, '_lyric_sig', ''):
                    self._lyric_sig = sig
                    self._lyric_revision = int(getattr(self, '_lyric_revision', 0) or 0) + 1
            key = '%s|%d|%d' % (track_id, len(main_lyric), 1 if trans_lyric else 0)
            if key != _SPLAYER_LOG.get('lyric'):
                _SPLAYER_LOG['lyric'] = key
                log('SPlayer直连歌词缓存', detail=(
                    'track=%s | chars=%d | trans=%d | word_timed=%d | duration=%.3fs') % (
                    track_id, len(main_lyric), 1 if trans_lyric else 0,
                    1 if word_timed else 0, float(duration_sec or 0.0)))
        except Exception as exc:
            self._set_error(exc)
            log('SPlayer直连歌词拉取失败', detail='track=%s' % track_id, exc=exc)
        finally:
            with self._lock:
                if generation == self._generation:
                    self._fetching = False

    def _run(self, generation, stop_event, wake_event):
        # Stop and restart replace the events without moving an old worker forward.
        while not stop_event.is_set():
            try:
                cfg = self._config_snapshot()
                if not cfg.get('enabled'):
                    with self._lock:
                        if generation != self._generation:
                            break
                        self._online = False
                        self._cover_url = ''
                        self._state = 'offline'
                        self._playing = False
                    self._poll_wait(1.0, wake_event)
                    continue
                if self._update_endpoint(cfg, generation) is None:
                    break
                with self._lock:
                    online = bool(self._online)
                if not online:
                    info = self._request_json('GET', '/api/info')
                    if stop_event.is_set():
                        break
                    with self._lock:
                        if generation != self._generation:
                            break
                        online = self._valid_info(info)
                        if online:
                            self._mark_online(info)
                        else:
                            self._note_failure('info')
                    if not online:
                        self._poll_wait(_SPLAYER_OFFLINE_INTERVAL, wake_event)
                        continue
                payload = self._request_json('GET', '/api/now-playing')
                if stop_event.is_set():
                    break
                if payload is None:
                    with self._lock:
                        if generation != self._generation:
                            break
                        self._note_failure('now-playing')
                    self._poll_wait(self._interval(), wake_event)
                    continue
                self._apply_now_playing(payload, generation)
                self._poll_wait(self._interval(), wake_event)
            except Exception as exc:
                with self._lock:
                    if generation != self._generation:
                        break
                    self._set_error(exc)
                    self._note_failure('loop')
                try:
                    self._poll_wait(_SPLAYER_OFFLINE_INTERVAL, wake_event)
                except Exception:
                    try:
                        time.sleep(_SPLAYER_OFFLINE_INTERVAL)
                    except Exception:
                        pass
        should_close = False
        with self._lock:
            if self._thread is threading.current_thread():
                self._thread = None
                should_close = True
        if should_close:
            try:
                self.close()
            except Exception:
                pass

    # -- public projections ------------------------------------------------------------
    def get_clock_snapshot(self):
        """Extrapolate the current clock and return a MediaSessionSync-shaped dict."""
        with self._lock:
            if not self._online:
                return None
            if not self._track_id and not self._title:
                return None
            state = self._state
            playing = bool(self._playing) and state == 'playing'
            position = float(self._position_ms or 0)
            duration = int(self._duration_ms or 0)
            speed = float(self._speed or 1.0)
            if speed <= 0:
                speed = 1.0
            offset = int(self._lyric_offset_ms or 0)
            anchor = float(self._anchor_mono_ms or 0.0)
            title = self._title
            artist = self._artist
            track_id = self._track_id
            track_path = self._track_path
            track_source = self._track_source
            album = self._album
            cover_url = self._cover_url
            metadata_mono = float(self._metadata_mono or 0.0)
            lyric_line_count = int(self._lyric_line_count or 0)
            now_mono = time.monotonic() * 1000.0
        elapsed = max(0.0, now_mono - anchor) if playing else 0.0
        raw = position + elapsed * speed
        live = raw + offset
        if duration > 0:
            raw = min(raw, float(duration))
            live = min(live, float(duration))
        raw = max(0.0, raw)
        live = max(0.0, live)
        status = 'playing' if playing else 'paused'
        return {
            'connected': True,
            'status': status,
            'position_ms': int(round(live)),
            'raw_position_ms': int(round(raw)),
            'duration_ms': int(duration) if duration > 0 else None,
            'title': title,
            'artist': artist,
            'media_title': title,
            'media_artist': artist,
            'source': 'splayer-direct',
            'media_source': 'splayer-direct',
            'position_source': 'splayer-direct',
            'position_anchor_mono': now_mono,
            'playback_rate': speed,
            'player_alive': True,
            'player_liveness': 'alive',
            'player_liveness_process': 'SPlayer-Next.exe',
            'player_liveness_serial': 0,
            'updated_at': time.time(),
            'media_metadata_mono': metadata_mono,
            'timeline_last_updated_ms': None,
            'sync_requested': False,
            'sync_waiting': False,
            'seek_serial': 0,
            'kugou_transport_generation': 0,
            'qq_transport_generation': 0,
            'track_id': track_id,
            'track_path': track_path,
            'track_source': track_source,
            'album': album,
            'cover_url': cover_url,
            'state': state,
            'is_finished': state == 'stopped',
            'speed': speed,
            'lyric_offset_ms': offset,
            'lyric_line_count': lyric_line_count,
            'lyric_available': bool(lyric_line_count > 0),
        }

    def get_lyrics(self):
        with self._lock:
            cached = self._lyric
            if not cached:
                return None
            return (str(cached[0]), str(cached[1]), float(cached[2]), bool(cached[3]))

    def refresh_lyrics(self):
        """Drop the cached lyric and refetch it (used by 显示语气词/和声 toggles)."""
        start_worker = False
        track_id = ''
        try:
            with self._lock:
                track_id = str(self._track_id or '')
                self._lyric_write_epoch += 1
                self._lyric = None
                self._lyric_track = ''
                self._lyric_attempted = ''
                self._lyric_empty = False
                self._lyric_attempt_mono = 0.0
                if track_id and not self._fetching:
                    self._fetching = True
                    generation, lyric_epoch = self._generation, self._lyric_write_epoch
                    start_worker = True
            if start_worker:
                threading.Thread(
                    target=self._fetch_lyrics_worker, args=(track_id, generation, lyric_epoch),
                    name='LimbusLyric-H96-SPlayerLyrics', daemon=True).start()
                return True
            try:
                self.notify('lyrics')
            except Exception:
                pass
            return False
        except Exception as exc:
            log('SPlayer直连歌词刷新失败', exc=exc)
            return False

    def status(self):
        with self._lock:
            return {
                'online': bool(self._online),
                'state': self._state,
                'playing': bool(self._playing),
                'title': self._title,
                'artist': self._artist,
                'track_id': self._track_id,
                'track_path': self._track_path,
                'track_source': self._track_source,
                'position_ms': int(self._position_ms or 0),
                'duration_ms': int(self._duration_ms or 0),
                'lyric_cached': bool(self._lyric is not None),
                'lyric_empty': bool(self._lyric_empty),
                'lyric_fetching': bool(self._fetching),
                'lyric_revision': int(getattr(self, '_lyric_revision', 0) or 0),
                'word_timed': bool(self._lyric[3]) if self._lyric else False,
                'has_translation': bool(self._lyric and self._lyric[1]),
                'lyric_line_count': int(self._lyric_line_count or 0),
                'thread_alive': bool(self._thread is not None and self._thread.is_alive()),
                'host': self._host,
                'port': self._port,
                'base_url': self._base_url,
                'failures': int(self._failures or 0),
                'last_error': self._last_error,
            }

    def send_transport(self, command):
        """Queue one transport POST on a daemon thread; never blocks Qt."""
        text = str(command or '').strip().lower()
        if text in ('playpause', 'play_pause', 'toggle', 'pause', 'play'):
            with self._lock:
                playing = bool(self._playing)
                online = bool(self._online)
            if not online:
                return False
            if text == 'pause' or (text in ('playpause', 'play_pause', 'toggle') and playing):
                endpoint = '/api/pause'
            else:
                endpoint = '/api/play'
        elif text in ('next', 'prev'):
            endpoint = '/api/next' if text == 'next' else '/api/prev'
        else:
            return False
        threading.Thread(
            target=self._post_transport, args=(endpoint,),
            name='LimbusLyric-H96-SPlayerTransport', daemon=True).start()
        return True

    def _post_transport(self, endpoint):
        payload = self._request_json('POST', endpoint)
        now = time.monotonic()
        if payload is None:
            if now - float(_SPLAYER_LOG.get('transport') or 0.0) >= 3.0:
                _SPLAYER_LOG['transport'] = now
                log('SPlayer直连控制失败', detail='endpoint=%s | error=%s' % (
                    endpoint, self._last_error or 'request-failed'))
        else:
            if now - float(_SPLAYER_LOG.get('transport') or 0.0) >= 3.0:
                _SPLAYER_LOG['transport'] = now
                log('SPlayer直连控制', detail='endpoint=%s | async=1' % endpoint)


def splayer_merge_translation_only(main_lyric, trans_lyric):
    """Merge partial translations into the full main track for ``trans_only`` mode.

    Mixed-language songs (e.g. mostly Chinese with a few Japanese/English lines) only
    populate ``translatedLyric`` on the foreign lines. Returning ``trans_lyric`` raw
    would drop every already-Chinese line; this helper substitutes translated lines by
    timestamp (+/-80ms) while preserving all remaining original lines intact.
    """
    main_text = str(main_lyric or '').strip()
    trans_text = str(trans_lyric or '').strip()
    if not main_text:
        return trans_text
    if not trans_text:
        return main_text
    trans_rows = _splayer_lrc_entries(trans_text)
    if not trans_rows:
        return main_text
    used_trans = set()

    def _pick_trans(target_ms):
        best_idx = None
        best_delta = 81
        for idx, (tms, _ttag, tbody) in enumerate(trans_rows):
            if idx in used_trans or not str(tbody or '').strip():
                continue
            delta = abs(int(tms) - int(target_ms))
            if delta < best_delta:
                best_delta = delta
                best_idx = idx
                if delta == 0:
                    break
        if best_idx is None:
            return None
        used_trans.add(best_idx)
        return trans_rows[best_idx]

    merged_rows = []
    for raw in main_text.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        line = raw.strip()
        if not line:
            continue
        parsed = _splayer_lrc_entries(line)
        if not parsed:
            continue
        at_ms, time_tag, body = parsed[0]
        matched = _pick_trans(at_ms)
        if matched is not None:
            body = matched[2]
            line = time_tag + body
        merged_rows.append((at_ms, line, _bilingual_dedup_norm(body)))

    for idx, (tms, ttag, tbody) in enumerate(trans_rows):
        if idx not in used_trans and str(tbody or '').strip():
            norm = _bilingual_dedup_norm(tbody)
            if _is_mostly_han(norm) and any(
                    abs(tms - ms) <= 420 and _is_mostly_han(other)
                    and _bilingual_same_translation(other, norm)
                    for ms, _, other in merged_rows):
                continue
            merged_rows.append((tms, ttag + tbody, norm))

    merged_rows.sort(key=lambda item: item[0])
    return '\n'.join(row[1] for row in merged_rows)


def _splayer_search_override(song_name, artist, trans_only=False, source='网易云',
                             provider_duration_ms=0, provider_track_id=None):
    """Return a direct lyric tuple for the matching SPlayer track, else None."""
    try:
        if not _splayer_enabled_fast():
            return None
        with _SPLAYER['lock']:
            bridge = _SPLAYER.get('bridge')
        if bridge is None or not bridge.is_online():
            return None
        snapshot = bridge.get_clock_snapshot()
        if snapshot is None:
            return None
        if not _splayer_title_match(song_name, snapshot.get('title')):
            return None
        expected = str(provider_track_id or '').strip().split('_')[0] if source == '网易云' else ''

        def matches_id(state):
            if not state:
                return False
            platform = str(state.get('track_source') or '').strip().lower()
            if platform not in ('netease', 'ncm', '网易云'):
                return False
            return str(state.get('track_id') or '').strip().split('_')[0] == expected

        # A matching title alone cannot prove the requested native NetEase ID.
        if expected and not matches_id(snapshot):
            return None
        # 1.16.0: an explicitly empty /api/lyrics answer releases the request to
        # LimbusLyric's native multi-source chain (NetEase/QQ/Kugou/mixed/wide).
        if bool(bridge.status().get('lyric_empty')):
            return None
        cached = bridge.get_lyrics()
        if not cached:
            return None
        main_lyric, trans_lyric, duration_sec, word_timed = cached
        if not str(main_lyric or '').strip():
            return None
        duration_ms = int(round(float(duration_sec or 0.0) * 1000.0))
        if duration_ms <= 0:
            duration_ms = int(snapshot.get('duration_ms') or provider_duration_ms or 0)
        rendered_main = _splayer_to_renderable(main_lyric, word_timed)
        if expected and not matches_id(bridge.get_clock_snapshot()):
            return None
        if trans_lyric and trans_only:
            merged = splayer_merge_translation_only(rendered_main, trans_lyric)
            return (merged, duration_ms)
        if trans_lyric:
            try:
                engine = _G.get('LyricSearchEngine')
                remember = getattr(engine, '_remember_bilingual_pair', None)
                if callable(remember):
                    # H95F5 maps the SPlayer-Next payload label back to 网易云.
                    for key in dict.fromkeys((str(source or '网易云'), '网易云')):
                        remember(song_name, artist, key, duration_ms, str(rendered_main), str(trans_lyric))
            except Exception as exc:
                log('SPlayer直连双语缓存失败', detail='song=%s' % song_name, exc=exc)
        return (rendered_main, duration_ms)
    except Exception as exc:
        log('SPlayer直连歌词匹配失败', detail='song=%s' % song_name, exc=exc)
        return None


# --------------------------------------------------------------------------------------
# SPlayer-Next empty-lyric fallback + user-confirmed LRC writeback (1.16.0)
#
# The bridge only ever *reads* SPlayer-Next.  A writeback happens exclusively after
# the user confirms it in the panel, and the exported document is a plain UTF-8
# LRC with ``[ti:]``/``[ar:]`` so SPlayer-Next's localLyricRepo can index it.
# --------------------------------------------------------------------------------------
def _splayer_record_key(record):
    """Stable identity of one fallback candidate (track id first, then title)."""
    if not isinstance(record, dict):
        return ''
    track_id = str(record.get('track_id') or '').strip()
    if track_id:
        return 'id:' + track_id
    return 'ttl:%s|%s' % (_clean(record.get('title')), _clean(record.get('artist')))


def _splayer_records_match(left, right):
    key = _splayer_record_key(left)
    return bool(key and key == _splayer_record_key(right))


def splayer_fallback_candidate():
    """Copy of the pending fallback lyric, or ``None`` for another SPlayer track.

    ``None`` is returned only when the currently playing SPlayer track can be
    proven to differ from the recorded candidate; without a bridge (or without a
    snapshot) the record is still returned so a manual writeback stays possible.
    """
    try:
        with _SPLAYER_FALLBACK['lock']:
            record = _SPLAYER_FALLBACK.get('record')
            if not isinstance(record, dict):
                return None
            out = dict(record)
    except Exception:
        return None
    try:
        with _SPLAYER['lock']:
            bridge = _SPLAYER.get('bridge')
        if bridge is None:
            return out
        snapshot = bridge.get_clock_snapshot()
        if not isinstance(snapshot, dict):
            return out
        current_id = str(snapshot.get('track_id') or '').strip()
        record_id = str(out.get('track_id') or '').strip()
        if current_id and record_id and current_id != record_id:
            return None
        current_title = str(snapshot.get('title') or '').strip()
        if current_title and not _splayer_title_match(out.get('title'), current_title):
            return None
        current_artist = str(snapshot.get('artist') or '').strip()
        record_artist = str(out.get('artist') or '').strip()
        if (current_artist and record_artist
                and not _artist_alias_match(current_artist, record_artist)):
            return None
    except Exception:
        pass
    return out


def _splayer_lookup_translation(song_name, artist, provider, duration_ms, main_lyric):
    """Translation already validated together with the main lyric by the engine."""
    try:
        engine = _G.get('LyricSearchEngine')
        getter = getattr(engine, '_cached_bilingual_pair_translation', None)
        if not callable(getter):
            return ''
        names = [str(provider or '').strip(), '网易云', 'QQ音乐', '酷狗']
        for name in names:
            if name not in ('网易云', 'QQ音乐', '酷狗'):
                continue
            text = str(getter(song_name, artist, name, duration_ms, main_lyric) or '')
            if text.strip():
                return text
    except Exception:
        pass
    return ''


def _splayer_capture_fallback(song_name, artist, source, result):
    """Remember a native-chain lyric found while SPlayer has no lyric of its own."""
    try:
        if not _splayer_enabled_fast():
            return False
        with _SPLAYER['lock']:
            bridge = _SPLAYER.get('bridge')
        if bridge is None or not bridge.is_online():
            return False
        snapshot = bridge.get_clock_snapshot()
        if not isinstance(snapshot, dict):
            return False
        if not _splayer_title_match(song_name, snapshot.get('title')):
            return False
        status = bridge.status()
        if not isinstance(status, dict):
            status = {}
        # SPlayer already owns a lyric for this track: never offer a writeback.
        if bool(status.get('lyric_cached')) or int(status.get('lyric_line_count') or 0) > 0:
            return False
        if bool(status.get('lyric_fetching')) and not bool(status.get('lyric_empty')):
            return False
        pair = _pair_of(result)
        main_lyric = str(pair[0] or '').strip()
        if not main_lyric:
            return False
        duration_ms = int(pair[1] or snapshot.get('duration_ms') or 0)
        provider = str(source or '').strip()
        try:
            engine = _G.get('LyricSearchEngine')
            meta = engine.last_provider_meta() if engine is not None else {}
            if isinstance(meta, dict) and str(meta.get('source') or '').strip():
                provider = str(meta.get('source')).strip()
        except Exception:
            pass
        trans_lyric = _splayer_lookup_translation(
            song_name, artist, provider, duration_ms, main_lyric)
        record = {
            'track_id': str(snapshot.get('track_id') or status.get('track_id') or '').strip(),
            'title': str(snapshot.get('title') or song_name or '').strip(),
            'artist': str(snapshot.get('artist') or artist or '').strip(),
            'track_path': str(status.get('track_path')
                              or snapshot.get('track_path') or '').strip(),
            'track_source': str(status.get('track_source')
                                or snapshot.get('track_source') or '').strip(),
            'main_lyric': main_lyric,
            'trans_lyric': str(trans_lyric or '').strip(),
            'provider': provider or '提词器多源',
            'saved_at': time.time(),
            'uploaded_path': '',
        }
        with _SPLAYER_FALLBACK['lock']:
            previous = _SPLAYER_FALLBACK.get('record')
            if isinstance(previous, dict) and _splayer_records_match(previous, record):
                same_lyric = (str(previous.get('main_lyric') or '') == main_lyric
                              and str(previous.get('trans_lyric') or '')
                              == record['trans_lyric'])
                if same_lyric:
                    return False
                # A re-query of the same track must not clear a confirmed writeback.
                record['uploaded_path'] = str(previous.get('uploaded_path') or '')
                record['saved_at'] = float(previous.get('saved_at') or record['saved_at'])
            _SPLAYER_FALLBACK['record'] = record
        log('SPlayer兜底歌词已记录', detail=(
            'track=%s | title=%s | provider=%s | chars=%d | trans=%d | path=%s') % (
            record['track_id'], record['title'], record['provider'], len(main_lyric),
            1 if record['trans_lyric'] else 0, record['track_path']))
        return True
    except Exception as exc:
        log('SPlayer兜底歌词记录失败', detail='song=%s' % song_name, exc=exc)
        return False


# -- standard LRC export ---------------------------------------------------------------
def _splayer_meta_text(value):
    text = str(value or '').replace('\r', ' ').replace('\n', ' ')
    return text.replace('[', '(').replace(']', ')').strip()


def _splayer_enh_ms(text):
    """Milliseconds of the first inline Enhanced-LRC ``<mm:ss.xxx>`` tag."""
    match = _SPLAYER_ENH_TAG_RE.search(str(text or ''))
    if match is None:
        return None
    second = int(match.group(2))
    if second >= 60:
        return None
    fraction = match.group(3) if match.group(3) is not None else match.group(4)
    return (int(match.group(1)) * 60 + second) * 1000 + _vocal_fraction_ms(fraction)


def _splayer_strip_enh_tags(text):
    return _SPLAYER_ENH_TAG_RE.sub('', str(text or ''))


def _splayer_yrc_body_text(body):
    parts = []
    for word in _SPLAYER_YRC_WORD_RE.finditer(str(body or '')):
        label = str(word.group(3) or '')
        if label:
            parts.append(label)
    if parts:
        return _splayer_strip_enh_tags(''.join(parts)).strip()
    return _splayer_strip_enh_tags(str(body or '')).strip()


def _splayer_lrc_entries(text):
    """Parse LRC / Enhanced-LRC / YRC into ``(ms, time_tag, body)`` rows."""
    entries = []
    for raw in str(text or '').replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        line = raw.strip()
        if not line:
            continue
        if _VOCAL_LRC_METADATA_RE.match(line):
            continue
        yrc = _SPLAYER_YRC_LINE_RE.match(line)
        if yrc is not None:
            ms = max(0, int(yrc.group(1)))
            body = _splayer_yrc_body_text(yrc.group(3))
            if body:
                entries.append((ms, '[%s]' % _splayer_lrc_timestamp(ms), body))
            continue
        times, spans, body = _vocal_line_timestamps(line)
        if times:
            # A normal (possibly multi-timestamp) LRC row keeps its own token;
            # only inline Enhanced-LRC word clocks are removed.
            cleaned = _splayer_strip_enh_tags(body).strip()
            if not cleaned:
                continue
            for ms, span in zip(times, spans):
                entries.append((max(0, int(ms)), line[span[0]:span[1]], cleaned))
            continue
        cleaned = _splayer_strip_enh_tags(line).strip()
        if not cleaned:
            continue
        first = _splayer_enh_ms(line)
        if first is None:
            entries.append((None, '', cleaned))
        else:
            entries.append((max(0, int(first)),
                            '[%s]' % _splayer_lrc_timestamp(first), cleaned))
    return entries


def _splayer_take_translation(ms, rows):
    """Pop the translation row closest to ``ms`` (exact first, then tolerance)."""
    best = None
    for index, row in enumerate(rows):
        row_ms = row[0]
        if row_ms is None:
            continue
        delta = abs(int(row_ms) - int(ms))
        if delta > _SPLAYER_TRANS_MATCH_MS:
            continue
        if best is None or delta < best[0]:
            best = (delta, index)
            if delta == 0:
                break
    if best is None:
        return None
    return rows.pop(best[1])


def splayer_build_export_lrc(title, artist, main_lyric, trans_lyric=''):
    """Build a standard UTF-8 LRC document for SPlayer-Next's local lyric repo.

    * ``[ti:]``/``[ar:]`` come first (SPlayer indexes the first 4096 bytes);
    * Enhanced-LRC inline word clocks and YRC word rows are flattened into
      ordinary ``[mm:ss.xxx]text`` rows, while already-standard rows keep their
      original timestamp token;
    * a translation row is attached directly below the row with the same
      timestamp (small rounding tolerance), which SPlayer renders as bilingual.
    """
    out = ['[ti:%s]' % _splayer_meta_text(title),
           '[ar:%s]' % _splayer_meta_text(artist)]
    timed = []
    untimed = []
    for entry in _splayer_lrc_entries(main_lyric):
        if entry[0] is None:
            untimed.append(entry)
        else:
            timed.append(entry)
    timed.sort(key=lambda row: row[0])
    pending = [row for row in _splayer_lrc_entries(trans_lyric) if row[0] is not None]
    rows = []
    for ms, tag, body in timed:
        rows.append((ms, len(rows), tag, body))
        match = _splayer_take_translation(ms, pending)
        if match is not None:
            rows.append((int(match[0]), len(rows), match[1], match[2]))
    while pending:
        row = pending.pop(0)
        rows.append((int(row[0]), len(rows), row[1], row[2]))
    rows.sort(key=lambda row: (row[0], row[1]))
    for _ms, _seq, tag, body in rows:
        out.append('%s%s' % (tag, body))
    for _ms, _tag, body in untimed:
        out.append(body)
    return '\n'.join(out).rstrip('\n') + '\n'


# -- writeback target + atomic upload --------------------------------------------------
def _splayer_dir_writable(directory):
    """True only when a tiny probe file can really be created and removed."""
    try:
        path = str(directory or '').strip()
        if not path or not os.path.isdir(path):
            return False
        probe = os.path.join(path, '.limbus-lyric-%s.tmp' % uuid.uuid4().hex[:10])
        with open(probe, 'wb') as fh:
            fh.write(b'')
        os.remove(probe)
        return True
    except Exception:
        return False


def splayer_lyric_staging_dir():
    """``%LOCALAPPDATA%\\LimbusLyric\\splayer_lyrics`` (created on demand)."""
    base = str(os.environ.get('LOCALAPPDATA') or '').strip() or _config_root()
    return os.path.join(base, 'LimbusLyric', _SPLAYER_LOCAL_LYRIC_DIRNAME)


def _splayer_safe_stem(record):
    title = _SPLAYER_FILENAME_BAD_RE.sub('_', str((record or {}).get('title') or ''))
    title = re.sub(r'\s+', ' ', title).strip().strip('.')
    if len(title) > 80:
        title = title[:80].rstrip(' .')
    if not title:
        title = 'SPlayer-Lyric'
    if title.lower() in _SPLAYER_RESERVED_NAMES:
        title = '_' + title
    safe_id = re.sub(r'[^0-9A-Za-z_-]+', '', str((record or {}).get('track_id') or ''))
    safe_id = safe_id[:40]
    return '%s.%s' % (title, safe_id) if safe_id else title


def _splayer_local_lyric_settings_candidates():
    """Read-only locations of SPlayer-Next's ``settings.json`` (incl. portable)."""
    out = []
    extra = []
    appdata = str(os.environ.get('APPDATA') or '').strip()
    local = str(os.environ.get('LOCALAPPDATA') or '').strip()
    if appdata:
        extra.append(os.path.join(appdata, 'SPlayer-Next', 'settings.json'))
    if local:
        extra.append(os.path.join(local, 'SPlayer-Next', 'app-data', 'config',
                                  'settings.json'))
        extra.append(os.path.join(local, 'Programs', 'SPlayer-Next', 'app-data',
                                  'config', 'settings.json'))
    try:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        extra.append(os.path.join(exe_dir, 'SPlayer-Next', 'app-data', 'config',
                                  'settings.json'))
        extra.append(os.path.join(exe_dir, '..', 'SPlayer-Next', 'UserData',
                                  'app-data', 'config', 'settings.json'))
    except Exception:
        pass
    for path in list(_splayer_settings_candidates()) + extra:
        if path and path not in out:
            out.append(path)
    return out


def _splayer_local_lyric_repo_dirs():
    """Read-only ``localLyric.repoDirs`` lookup; returns existing directories."""
    for path in _splayer_local_lyric_settings_candidates():
        data = _read_json(path, None)
        if not isinstance(data, dict):
            continue
        section = data.get('localLyric')
        if not isinstance(section, dict):
            section = data.get('local_lyric')
        if not isinstance(section, dict):
            nested = data.get('settings')
            if isinstance(nested, dict):
                section = nested.get('localLyric') or nested.get('local_lyric')
        if not isinstance(section, dict):
            continue
        raw = section.get('repoDirs')
        if raw is None:
            raw = section.get('repo_dirs')
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            continue
        out = []
        for item in raw:
            if isinstance(item, dict):
                item = (item.get('path') or item.get('dir')
                        or item.get('root') or item.get('value'))
            text = str(item or '').strip()
            if not text:
                continue
            text = os.path.expanduser(os.path.expandvars(text))
            if text not in out:
                out.append(text)
        existing = [directory for directory in out if os.path.isdir(directory)]
        if existing:
            return existing
    return []


def splayer_resolve_upload_target(record):
    """Decide where a fallback lyric should be written.

    Priority: a sidecar next to the imported local audio file, then the first
    existing ``localLyric.repoDirs`` folder, then the LimbusLyric staging folder
    the user can add to SPlayer-Next's local-lyric settings.
    """
    record = record if isinstance(record, dict) else {}
    stem = _splayer_safe_stem(record)
    track_path = str(record.get('track_path') or '').strip()
    if track_path.lower().startswith('file://'):
        track_path = track_path[7:]
        if re.match(r'^/[A-Za-z]:', track_path):
            track_path = track_path[1:]
        try:
            from urllib.parse import unquote
            track_path = unquote(track_path)
        except Exception:
            pass
    if track_path and os.path.isabs(track_path):
        directory = os.path.dirname(track_path)
        base = os.path.splitext(os.path.basename(track_path))[0]
        if directory and _splayer_dir_writable(directory):
            return {'path': os.path.join(directory, (base or stem) + '.lrc'),
                    'mode': 'sidecar'}
    for directory in _splayer_local_lyric_repo_dirs():
        if _splayer_dir_writable(directory):
            return {'path': os.path.join(directory, stem + '.lrc'), 'mode': 'repo'}
    return {'path': os.path.join(splayer_lyric_staging_dir(), stem + '.lrc'),
            'mode': 'staging'}


def _write_text_atomic(path, text, *, create_only=False):
    """Write UTF-8 text through a unique temp file and ``os.replace``."""
    directory = os.path.dirname(path) or '.'
    os.makedirs(directory, exist_ok=True)
    last_exc = None
    for attempt in range(3):
        tmp = '%s.%d.%d.%s.tmp' % (
            path, os.getpid(), threading.get_ident(), uuid.uuid4().hex[:8])
        try:
            with open(tmp, 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(text)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except Exception:
                    pass
            if not create_only:
                os.replace(tmp, path)
            elif os.name == 'nt':
                os.rename(tmp, path)  # Fails if a competing writer created the file.
            else:
                os.link(tmp, path)
                os.unlink(tmp)
            return True
        except Exception as exc:
            last_exc = exc
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass
            if attempt < 2:
                try:
                    time.sleep(0.05 * (attempt + 1))
                except Exception:
                    pass
    if last_exc is not None:
        raise last_exc
    return False


def splayer_upload_lyric_to_player(record=None, overwrite=True):
    """Export the candidate as standard LRC and write it back to SPlayer-Next."""
    rec = record if isinstance(record, dict) else splayer_fallback_candidate()
    if not isinstance(rec, dict) or not str(rec.get('main_lyric') or '').strip():
        return {'ok': False, 'reason': 'no-candidate', 'path': ''}
    try:
        text = splayer_build_export_lrc(
            rec.get('title'), rec.get('artist'), rec.get('main_lyric'),
            rec.get('trans_lyric') or '')
    except Exception as exc:
        log('SPlayer回传歌词生成失败', exc=exc)
        return {'ok': False, 'reason': 'export-failed', 'path': ''}
    try:
        target = splayer_resolve_upload_target(rec)
    except Exception as exc:
        log('SPlayer回传歌词路径解析失败', exc=exc)
        return {'ok': False, 'reason': 'no-target', 'path': ''}
    path = str(target.get('path') or '')
    mode = str(target.get('mode') or 'staging')
    if not path:
        return {'ok': False, 'reason': 'no-target', 'path': ''}
    if not overwrite and os.path.exists(path):
        return {'ok': False, 'reason': 'exists', 'path': path}
    try:
        _write_text_atomic(path, text)
    except Exception as exc:
        log('SPlayer回传歌词写入失败', detail='path=%s | mode=%s' % (path, mode), exc=exc)
        return {'ok': False, 'reason': 'write-failed', 'path': path}
    try:
        rec['uploaded_path'] = path
        with _SPLAYER_FALLBACK['lock']:
            current = _SPLAYER_FALLBACK.get('record')
            if isinstance(current, dict) and _splayer_records_match(current, rec):
                current['uploaded_path'] = path
    except Exception:
        pass
    log('SPlayer回传歌词已写入', detail=(
        'path=%s | mode=%s | chars=%d | track=%s | title=%s') % (
        path, mode, len(text), str(rec.get('track_id') or ''),
        str(rec.get('title') or '')))
    return {'ok': True, 'path': path, 'mode': mode, 'chars': len(text)}


def _splayer_panel_selected():
    try:
        panel = _get_ext_panel()
        combo = getattr(panel, 'player_combo', None) if panel is not None else None
        if combo is not None:
            return str(combo.currentText() or '').strip() == SPLAYER_PLAYER_NAME
    except Exception:
        pass
    return False


def _splayer_other_playing(snapshot, direct=None):
    try:
        if not isinstance(snapshot, dict):
            return False
        if str(snapshot.get('status') or '').lower() != 'playing':
            return False
        # 1.18.1: never mistake SPlayer-Next's own lagging Windows GSMTC session
        # for "another player" right after the user clicks Pause.
        for key in ('media_source', 'source', 'player_liveness_process'):
            val = str(snapshot.get(key) or '').lower()
            if 'splayer' in val:
                return False
        if isinstance(direct, dict):
            d_title = _clean(direct.get('title'))
            if d_title:
                s_title = _clean(snapshot.get('media_title') or snapshot.get('title'))
                if s_title and (s_title == d_title or d_title in s_title or s_title in d_title):
                    return False
        return True
    except Exception:
        return False


def _splayer_state_fallback(sync):
    try:
        state = getattr(sync, '_state', None)
        if isinstance(state, dict):
            return dict(state)
    except Exception:
        pass
    return {}


def _merge_splayer_snapshot(base, direct):
    out = dict(base) if isinstance(base, dict) else {}
    if isinstance(direct, dict):
        out.update(direct)
    return out


def _make_splayer_snapshot_wrapper(original, label):
    @functools.wraps(original)
    def _h96_splayer_snapshot(sync_self, *args, **kwargs):
        try:
            if not _splayer_enabled_fast():
                with _SPLAYER['lock']:
                    _SPLAYER['takeover_active'] = False
                return original(sync_self, *args, **kwargs)
            bridge = _splayer_bridge(auto_start=True)
            if bridge is None:
                return original(sync_self, *args, **kwargs)
            direct = bridge.get_clock_snapshot()
            if direct is not None and (
                    direct.get('status') == 'playing' or _splayer_panel_selected()):
                with _SPLAYER['lock']:
                    _SPLAYER['takeover_active'] = True
                # Do not call the heavy/lagging GSMTC snapshot while SPlayer owns
                # the clock (or when SPlayer-Next is explicitly selected as the
                # active player).  Its committed state is still used for fallback keys.
                return _merge_splayer_snapshot(_splayer_state_fallback(sync_self), direct)
            base = original(sync_self, *args, **kwargs)
            if not isinstance(base, dict):
                return base
            if _splayer_other_playing(base, direct):
                with _SPLAYER['lock']:
                    _SPLAYER['takeover_active'] = False
                return base
            if direct is not None:
                with _SPLAYER['lock']:
                    _SPLAYER['takeover_active'] = True
                return _merge_splayer_snapshot(base, direct)
            with _SPLAYER['lock']:
                _SPLAYER['takeover_active'] = False
            return base
        except Exception as exc:
            log('SPlayer直连快照失败', detail='hook=%s' % label, exc=exc)
            try:
                return original(sync_self, *args, **kwargs)
            except Exception:
                return {}
    try:
        _h96_splayer_snapshot._h96_splayer = True
        _h96_splayer_snapshot._limbus_layer = EXT_TAG
    except Exception:
        pass
    return _h96_splayer_snapshot


def _patch_splayer_sync(g):
    """Safely wrap ``MediaSessionSync.snapshot`` / ``snapshot_clock``."""
    cls = (g or {}).get('MediaSessionSync')
    if cls is None:
        log('SPlayer直连时钟未安装', detail='MediaSessionSync missing')
        return False
    patched = False
    for label in ('snapshot', 'snapshot_clock'):
        original = getattr(cls, label, None)
        if not callable(original):
            continue
        if getattr(original, '_h96_splayer', False):
            patched = True
            continue
        try:
            setattr(cls, label, _make_splayer_snapshot_wrapper(original, label))
            patched = True
        except Exception as exc:
            log('SPlayer直连时钟包装失败', detail='hook=%s' % label, exc=exc)
    _STATE['splayer_sync'] = bool(patched)
    if patched:
        log('SPlayer直连时钟已安装', detail=(
            'hooks=snapshot+snapshot_clock | takeover=playing-first | fallback=paused-other-player'))
    return patched


def _patch_splayer_ui(control_panel):
    """Install the SPlayer checkbox on every panel constructed after install."""
    if control_panel is None:
        return False
    original_init = getattr(control_panel, '__init__', None)
    if not callable(original_init):
        return False
    if getattr(original_init, '_h96_splayer_ui', False):
        return True

    def _ext_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        try:
            _install_splayer_direct_ui(self)
        except Exception as exc:
            log('初始化SPlayer直连开关失败', exc=exc)

    try:
        _ext_init._h96_splayer_ui = True
        _ext_init._limbus_layer = EXT_TAG
    except Exception:
        pass
    try:
        control_panel.__init__ = _ext_init
        return True
    except Exception as exc:
        log('SPlayer直连开关安装失败', exc=exc)
        return False


def _splayer_media_transport(command):
    """Route transport to SPlayer only while it is the active clock owner."""
    text = str(command or '').strip().lower()
    if text not in ('playpause', 'play_pause', 'next', 'prev'):
        return False
    if not _splayer_enabled_fast():
        return False
    with _SPLAYER['lock']:
        bridge = _SPLAYER.get('bridge')
        takeover = bool(_SPLAYER.get('takeover_active'))
    if bridge is None or not bridge.is_online():
        return False
    direct = bridge.get_clock_snapshot()
    if direct is None:
        return False
    if not takeover and direct.get('status') != 'playing':
        return False
    with _SPLAYER['lock']:
        _SPLAYER['takeover_active'] = True
    try:
        bridge.send_transport(text)
    except Exception as exc:
        log('SPlayer直连媒体键队列失败', detail='command=%s' % text, exc=exc)
    # The active owner was handled or intentionally dropped; never broadcast a
    # second transport command to unrelated media applications.
    return True


# --------------------------------------------------------------------------------------
# Player-combo registration (1.18.0)
# --------------------------------------------------------------------------------------
def _splayer_process_hint_is_self(source, process_name):
    """1.18.0: ``splayer-direct`` snapshots belong to the selected SPlayer process."""
    try:
        source_text = str(source or '').strip().lower()
        hint_text = str(process_name or '').strip().lower()
    except Exception:
        return False
    if source_text == 'splayer-direct' and _splayer_enabled_fast() and _SPLAYER.get('takeover_active'):
        return True
    if not hint_text or 'splayer' not in hint_text:
        return False
    return source_text == 'splayer-direct' or 'splayer' in source_text


def _patch_splayer_source_match(module_globals):
    """Teach ``MediaSessionSync._source_matches_process_hint`` about SPlayer-Next.

    The host only knows the three GSMTC aliases (cloudmusic/qqmusic/kgmusic), so a
    snapshot whose ``media_source`` is ``splayer-direct`` was rejected whenever the
    user selected SPlayer-Next in the player combo.  The wrapper answers that one
    pair directly and forwards every other call to the untouched original.
    """
    cls = (module_globals or {}).get('MediaSessionSync')
    if cls is None:
        return False
    existing = getattr(cls, '_source_matches_process_hint', None)
    if not callable(existing):
        return False
    if getattr(existing, '_limbus_splayer_source_hint', False):
        return True
    descriptor = None
    try:
        descriptor = cls.__dict__.get('_source_matches_process_hint')
    except Exception:
        descriptor = None
    try:
        if isinstance(descriptor, classmethod):
            base = descriptor.__func__

            def _wrapped(klass, source, process_name, *args, **kwargs):
                if _splayer_process_hint_is_self(source, process_name):
                    return True
                return base(klass, source, process_name, *args, **kwargs)

            wrapper = classmethod(_wrapped)
        else:
            def _wrapped(*args, **kwargs):
                source = kwargs.get('source')
                process_name = kwargs.get('process_name')
                if source is None and len(args) >= 2:
                    source, process_name = args[-2], args[-1]
                if _splayer_process_hint_is_self(source, process_name):
                    return True
                return existing(*args, **kwargs)

            wrapper = _wrapped
        _wrapped._limbus_splayer_source_hint = True
        _wrapped._limbus_splayer_source_hint_pre = existing
        setattr(cls, '_source_matches_process_hint', wrapper)
        log('SPlayer-Next进程匹配已安装',
            detail='hook=MediaSessionSync._source_matches_process_hint | '
                   'source=splayer-direct | process=SPlayer-Next.exe')
        return True
    except Exception as exc:
        log('SPlayer-Next进程匹配安装失败', exc=exc)
        return False


def _patch_splayer_zero_touch(module_globals):
    """Connect the native ControlPanel bootstrap to the registered SPlayer option."""
    panel_cls = module_globals.get('ControlPanel')
    original_arm = getattr(panel_cls, '_arm_zero_touch_selected_player', None)
    original_warmup = getattr(panel_cls, '_warmup_selected_player', None)
    if not callable(original_arm) or not callable(original_warmup):
        return False
    if getattr(panel_cls, '_ext_splayer_zero_touch_patched', False):
        return True

    def selected(panel):
        return str(panel.player_combo.currentText() or '') == SPLAYER_PLAYER_NAME

    def can_arm(panel):
        return (module_globals.get('BUILTIN_ZERO_TOUCH_BOOTSTRAP_ENABLED', True)
                and not getattr(panel, '_is_started', False)
                and not getattr(panel, '_ext_splayer_zero_touch_stopped', False)
                and panel.auto_track_check.isChecked())

    def reset(panel):
        panel._is_started = False
        panel._auto_armed = False
        panel._zero_touch_armed = False
        panel._zero_touch_player = ''
        panel._zero_touch_first_attach_pending = False
        panel._zero_touch_armed_mono = 0.0

    def start_sync(panel):
        player = (getattr(panel, 'players', None) or {}).get(SPLAYER_PLAYER_NAME) or {}
        process = str(player.get('process') or SPLAYER_PLAYER_SPEC['process'])
        _splayer_auto_start_bridge(panel)
        panel.media_sync.start(process)

    def schedule(delay, fn):
        single_shot = getattr(module_globals.get('QTimer'), 'singleShot', None)
        if not callable(single_shot):
            return False
        single_shot(delay, _safe_slot(fn))
        return True

    @functools.wraps(original_arm)
    def arm(panel):
        if not selected(panel):
            return original_arm(panel)
        try:
            if not can_arm(panel):
                return
            start_sync(panel)
            panel._is_started = True
            panel._auto_armed = True
            panel._zero_touch_armed = True
            panel._zero_touch_player = SPLAYER_PLAYER_NAME
            panel._zero_touch_first_attach_pending = (
                not bool(getattr(panel, '_loaded_track_key', ''))
                or str(getattr(panel, '_loaded_player', '') or '') != SPLAYER_PLAYER_NAME
            )
            panel._zero_touch_armed_mono = time.monotonic()

            def monitor_selected():
                if selected(panel) and panel._is_started and panel._zero_touch_armed:
                    panel._monitor_track_change()

            schedule(80, monitor_selected)
            panel.status.setText('状态：SPlayer-Next 自动读词已就绪；检测到歌曲后将自动读取并显示歌词')
            log('SPlayer-Next零操作启动已武装')
        except Exception as exc:
            reset(panel)
            log('SPlayer-Next零操作启动失败', exc=exc)

    @functools.wraps(original_warmup)
    def warmup(panel):
        was_selected = getattr(panel, '_ext_splayer_last_selected', None)
        panel._ext_splayer_last_selected = selected(panel)
        if not panel._ext_splayer_last_selected:
            return original_warmup(panel)
        try:
            switched = was_selected is False or (
                was_selected is None and getattr(panel, '_zero_touch_player', '') not in ('', SPLAYER_PLAYER_NAME))
            if switched and panel.auto_track_check.isChecked():
                panel._ext_splayer_zero_touch_stopped = False
            if (getattr(panel, '_zero_touch_armed', False)
                    and getattr(panel, '_zero_touch_player', '') != SPLAYER_PLAYER_NAME):
                reset(panel)
            start_sync(panel)
            if can_arm(panel):
                def arm_selected():
                    if selected(panel):
                        panel._arm_zero_touch_selected_player()

                if not schedule(0, arm_selected):
                    arm_selected()
        except Exception as exc:
            log('SPlayer-Next同步预热失败', exc=exc)

    original_start = getattr(panel_cls, 'start', None)
    if callable(original_start):
        @functools.wraps(original_start)
        def start(panel, *args, **kwargs):
            panel._ext_splayer_zero_touch_stopped = False
            return original_start(panel, *args, **kwargs)

        panel_cls.start = start

    original_stop = getattr(panel_cls, 'stop', None)
    if callable(original_stop):
        @functools.wraps(original_stop)
        def stop(panel, *args, **kwargs):
            # The host clears all arming flags on Stop, so remember the user's
            # intent separately from the flags of a panel that just launched.
            result = original_stop(panel, *args, **kwargs)
            panel._ext_splayer_zero_touch_stopped = True
            try:
                panel._ext_splayer_last_selected = selected(panel)
            except Exception:
                panel._ext_splayer_last_selected = None
            return result

        panel_cls.stop = stop
    panel_cls._arm_zero_touch_selected_player = arm
    panel_cls._warmup_selected_player = warmup
    panel_cls._ext_splayer_zero_touch_patched = True
    return True


# limbus-splayer-sync-mode-v1
def _splayer_prune_players(players):
    if isinstance(players, dict):
        players.pop('Spotify', None)


def _splayer_legacy_selection(panel, g):
    # A missing item makes Qt silently select the first entry before settings restore.
    if getattr(panel, '_ext_player_config_checked', False):
        return False
    panel._ext_player_config_checked = True
    try:
        load = g.get('load_all_config')
        return callable(load) and (load().get('settings') or {}).get('player') == 'Spotify'
    except Exception:
        return False


def _splayer_restore_player(panel, previous='', legacy=False):
    """Repair a removed selection without sending intermediate combo changes."""
    _splayer_prune_players(getattr(panel, 'players', None))
    combo = getattr(panel, 'player_combo', None)
    if combo is None:
        return
    try:
        current = str(combo.currentText() or '')
        legacy = legacy or current == 'Spotify' or previous == 'Spotify'
        blocked = combo.blockSignals(True)
        try:
            for i in reversed(range(combo.count())):
                if combo.itemText(i) == 'Spotify':
                    combo.removeItem(i)
            if legacy or not (previous or current):
                try:
                    direct = bool(splayer_direct_cfg().get('enabled'))
                except Exception:
                    direct = False
                previous = SPLAYER_PLAYER_NAME if direct else '网易云音乐'
            index = combo.findText(previous) if previous else -1
            if index < 0 and not combo.currentText():
                index = combo.findText('网易云音乐')
                if index < 0 and combo.count():
                    index = 0
            if index >= 0 and combo.currentIndex() != index:
                combo.setCurrentIndex(index)
        finally:
            combo.blockSignals(blocked)
    except Exception as exc:
        log('播放器列表回退失败', exc=exc)


def _splayer_filter_player_options(g):
    _splayer_prune_players(g.get('DEFAULT_PLAYERS'))
    order = g.get('PLAYER_BUILTIN_ORDER')
    if isinstance(order, (list, tuple)) and 'Spotify' in order:
        g['PLAYER_BUILTIN_ORDER'] = type(order)(name for name in order if name != 'Spotify')
    cls = g.get('ControlPanel')
    original = getattr(cls, 'refresh_player_list', None)
    if not callable(original) or getattr(original, '_ext_sync_players', False):
        return

    @functools.wraps(original)
    def refresh(panel, *args, **kwargs):
        combo = getattr(panel, 'player_combo', None)
        previous = str(combo.currentText() or '') if combo is not None else ''
        legacy = _splayer_legacy_selection(panel, g)
        players = getattr(panel, 'players', None)
        _splayer_prune_players(players)
        if isinstance(players, dict):
            players.setdefault(SPLAYER_PLAYER_NAME, dict(SPLAYER_PLAYER_SPEC))
        finder = getattr(combo, 'findText', None)
        if previous == 'Spotify' or (callable(finder) and finder('Spotify') >= 0):
            _splayer_restore_player(panel, previous)
        result = original(panel, *args, **kwargs)
        _splayer_restore_player(panel, previous, legacy)
        update_mode = getattr(panel, '_ext_sync_mode_refresh', None)
        if callable(update_mode):
            update_mode()
        return result

    refresh._ext_sync_players = True
    cls.refresh_player_list = refresh


def _splayer_is_super_mode(panel, state=None):
    state = state if isinstance(state, dict) else splayer_direct_status()
    if not state.get('enabled'):
        return False
    combo = getattr(panel, 'player_combo', None)
    return bool((combo is not None and combo.currentText() == SPLAYER_PLAYER_NAME)
                or (state.get('online') and (str(state.get('state') or '') == 'playing'
                                           or _SPLAYER.get('takeover_active'))))


_SYNC_MODE_GLASS = """
QFrame#extSyncModeCard {
    background: rgba(20, 21, 27, 190); border: 1px solid rgba(238, 229, 226, 28);
    border-radius: 10px;
}
QFrame#extSyncModeCard[syncMode="super"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(54, 31, 41, 224),
                stop:0.55 rgba(23, 20, 28, 228), stop:1 rgba(18, 22, 33, 224));
    border: 1px solid rgba(196, 138, 150, 128); border-radius: 12px;
}
QFrame#extSyncModeCard QLabel, QFrame#extSyncModeCard QCheckBox {
    background: transparent; color: #e7e1de; border: none; padding: 0; font-size: 12px;
}
QFrame#extSyncModeCard QCheckBox { spacing: 6px; }
QFrame#extSyncModeCard QCheckBox::indicator {
    width: 13px; height: 13px; border-radius: 4px; border: 1px solid #897980; background: #1d1b22;
}
QFrame#extSyncModeCard QCheckBox::indicator:checked {
    border: 2px solid #e5b7bc; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #b57d88,stop:1 #874e60);
}
QFrame#extSyncModeCard QLabel#extSyncModeTitle { color: #f3ece9; font-size: 13px; font-weight: bold; }
QFrame#extSyncModeCard QLabel#extSyncModeSubtitle { color: #c2b7b5; padding: 1px 0; }
QFrame#extSyncModeCard QLabel#extSyncModeBadge, QFrame#extSyncModeCard QLabel#extSplayerDirectStatus {
    font-size: 11px; font-weight: 600; padding: 4px 8px; border-radius: 10px;
    background: rgba(230,222,219,19); color: #ccc5c4;
}
QFrame#extSyncModeCard[syncMode="super"] QLabel#extSyncModeBadge {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #b57d88,stop:1 #904e64);
    color: #fff8f6; border: 1px solid rgba(255,207,204,80); font-weight: bold;
}
QFrame#extSyncModeCard QLabel#extSplayerDirectStatus[statusKind="live"] {
    background: rgba(63,183,139,36); color: #9ee6c6;
}
QFrame#extSyncModeCard QLabel#extSplayerDirectStatus[statusKind="paused"] {
    background: rgba(224,162,86,36); color: #edc694;
}
QFrame#extSyncModeCard QPushButton {
    background: rgba(255,246,242,14); color: #e7e1de; padding: 5px 11px;
    border: 1px solid rgba(238,229,226,40); border-radius: 7px; font-size: 12px;
}
QFrame#extSyncModeCard QPushButton:hover { background: rgba(181,125,136,48); border-color: #b57d88; }
QFrame#extSyncModeCard QPushButton#extSplayerUploadBtn:enabled { border-color: #b57d88; color: #f4cdd1; }
QFrame#extSyncModeCard QPushButton:disabled { color: #93888e; background: rgba(255,255,255,6); }
QFrame#extSyncModeCard[syncMode="super"] QPushButton#extSplayerAiReviewBtn {
    color: #fff8f6; background: #9d6873; border: 1px solid #b57d88; font-weight: bold; padding: 6px 14px;
}
QFrame#extSyncModeCard[syncMode="super"] QPushButton#extSplayerAiReviewBtn:hover { background: #b27683; }
"""

_SYNC_MODE_PILL = """
QLabel#extPlayerModePill {
    color: #cec6c4; background: rgba(224,216,214,18); border: 1px solid rgba(224,216,214,34);
    font-size: 11px; font-weight: bold; border-radius: 10px; padding: 3px 9px;
}
QLabel#extPlayerModePill[syncMode="super"] {
    color: #f2c7cb; background: rgba(157,104,115,50); border-color: rgba(196,138,150,108);
}
"""


def _splayer_insert_mode_card(card, player_layout, source_layout, anchor):
    for row, offset in ((player_layout, 1), (source_layout, 0)):
        if row is None:
            continue
        parent = row.parent()
        if not callable(getattr(parent, 'insertWidget', None)):
            continue
        for i in range(parent.count()):
            if parent.itemAt(i).layout() is row:
                parent.insertWidget(i + offset, card)
                return True
    return _insert_after(anchor, [card])


# limbus-sync-mode-comparison-v1
_SYNC_COMPARE_ROWS = (
    ('适用播放器',
     '网易云音乐、QQ音乐、酷狗音乐，以及支持通用媒体会话（SMTC）的播放器。',
     '专用于 SPlayer-Next，直接使用播放器提供的播放状态与歌词。'),
    ('同步方式与时钟精度',
     '通过系统媒体会话（SMTC）和窗口识别跟随播放。进度更新频率取决于播放器。',
     '通过本机 HTTP 直连读取毫秒级时钟。暂停、切歌或拖动进度后重新对齐，避免误差累积。'),
    ('歌词获取与界面层级',
     '显示「歌词源」「混合词源」和「优先…」。可自行选择外部歌词源、调整搜索顺序。',
     '直接读取 SPlayer-Next 的原曲歌词，自动收起歌词源栏。原曲无词时，后台仍按原有顺序多源检索。'),
    ('逐字卡拉OK与双语翻译',
     '取决于外部词源，常见为逐行歌词，部分曲目提供翻译或逐字时间戳。',
     '原曲提供相应数据时，可直通逐字卡拉OK时间戳、原文与译文、罗马音和背景和声。'),
    ('AI 乐评与双语歌词回传',
     '可打开「AI 乐评」回看本地历史记录，无需联动播放器插件。',
     '自动安装并联动「AI 音乐助手」。配置模型后可实时生成长篇乐评、翻译外语歌，保留逐字时间轴写入 .ttml，由本地歌词库热加载。无词曲目找到歌词后可一键「回传歌词」。'),
    ('首次安装与模式切换',
     '全新独立安装默认使用普通模式。切回其他播放器或取消勾选「直连」，即可恢复歌词源栏。',
     '在「播放器」中选择 SPlayer-Next，或勾选「启用 SPlayer 直连」。已启用直连的旧配置会保留。'),
    ('前置条件',
     '开箱即用，无需额外设置。',
     '在 SPlayer-Next「设置 → 外部 API」开启服务，默认端口 14558。使用 AI 歌词回传时，请同时启用本地歌词库。'),
)

_SYNC_COMPARE_QSS = """
QDialog#extSyncModeCompareDialog {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #2d2028,stop:0.38 #18171e,stop:1 #13151c);
}
QDialog#extSyncModeCompareDialog QLabel {
    color: #e7e1de; background: transparent; border: none; padding: 0; font-size: 13px;
}
QDialog#extSyncModeCompareDialog QLabel#compareTitle {
    font-size: 19px; font-weight: bold; color: #fff8f6;
}
QDialog#extSyncModeCompareDialog QLabel#compareState {
    color: #f8dbdc; background: rgba(181,125,136,42); border: 1px solid rgba(204,149,157,86);
    font-size: 12px; font-weight: bold; border-radius: 12px; padding: 4px 11px;
}
QDialog#extSyncModeCompareDialog QScrollArea, QWidget#compareViewport, QWidget#compareBody {
    background: transparent; border: none;
}
QDialog#extSyncModeCompareDialog QLabel[modeColumn="standard"],
QDialog#extSyncModeCompareDialog QLabel[modeColumn="super"] {
    padding: 9px 13px; border-radius: 9px; font-weight: bold; font-size: 14px;
    background: #2c2c35; color: #ebe5e3;
}
QDialog#extSyncModeCompareDialog QLabel[modeColumn="super"] {
    color: #fff8f6;
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #9d6873,stop:1 #724758);
}
QDialog#extSyncModeCompareDialog QFrame#compareRow {
    background: rgba(255,248,246,9); border: 1px solid rgba(238,229,226,27); border-radius: 11px;
}
QDialog#extSyncModeCompareDialog QLabel#compareHeading {
    color: #f1bdc5; font-size: 13px; font-weight: bold;
}
QDialog#extSyncModeCompareDialog QLabel#compareDirect {
    color: #fff1ef; border-left: 1px solid rgba(181,125,136,104); padding-left: 13px;
}
QDialog#extSyncModeCompareDialog QScrollBar:vertical {
    width: 7px; background: transparent; margin: 0;
}
QDialog#extSyncModeCompareDialog QScrollBar::handle:vertical {
    background: #825d6b; border-radius: 3px; min-height: 32px;
}
QDialog#extSyncModeCompareDialog QScrollBar::handle:vertical:hover { background: #b57d88; }
QDialog#extSyncModeCompareDialog QScrollBar::add-line:vertical,
QDialog#extSyncModeCompareDialog QScrollBar::sub-line:vertical { height: 0; }
QDialog#extSyncModeCompareDialog QScrollBar::add-page:vertical,
QDialog#extSyncModeCompareDialog QScrollBar::sub-page:vertical { background: transparent; }
QDialog#extSyncModeCompareDialog QPushButton {
    background: #2c2931; color: #e7e1de; padding: 7px 17px; border-radius: 8px;
    border: 1px solid rgba(238,229,226,48); font-size: 13px;
}
QDialog#extSyncModeCompareDialog QPushButton:hover { background: #43313b; border-color: #b57d88; }
QDialog#extSyncModeCompareDialog QPushButton#compareSwitch {
    background: #9d6873; color: #fff8f6; font-weight: bold; border-color: #b57d88;
}
QDialog#extSyncModeCompareDialog QPushButton#compareSwitch:hover { background: #b27683; }
"""


# Each page owns its copy and scroll position. A non-numeric badge marks a tip.
_BEGINNER_TUTORIAL_TABS = (
    ('① 普通模式 · 3步上手',
     '第一次使用，可以先放一首喜欢的歌。用平时的网易云音乐、QQ音乐或酷狗音乐，跟着下面 3 步，通常 1 分钟左右就能看到桌面歌词。无需安装 SPlayer、插件，也无需配置 AI（人工智能）。',
     (
         ('先看', '在「播放」页找到顶部的模式卡片',
          '如果卡片上写着「普通模式」，就可以从第 1 步开始了。如果显示「超级模式」，取消勾选「直连」（普通模式下叫「启用 SPlayer 直连」），再把「播放器」选回平时用的听歌软件。点「模式区别」也可以了解两种用法。'),
         ('1', '先让歌声响起来',
          '打开网易云音乐、QQ音乐或酷狗音乐，选一首熟悉的歌，点播放。听到歌声、看到进度条在动，再回提词器。没选歌或正在暂停时，提词器可能读不到歌名。\n'
          '用网页或其他软件听歌？如果列表里有「通用媒体会话（SMTC）」，可以试选它。这是让 Windows 把正在播放的歌名和进度告诉提词器的方式，需要播放器支持。'),
         ('2', '回到提词器「播放」页，确认这 3 件事',
          '① 点顶部「播放器」右边的下拉框，选刚才正在放歌的软件。比如用 QQ音乐听歌，这里就选「QQ音乐」。\n'
          '② 在「歌词源」旁勾选「混合词源」。「歌词源」指提供歌词的平台。勾选后，如果一家没找到歌词，提词器会自动去其他平台找。\n'
          '③ 勾选「自动读词」。以后你切到下一首歌，提词器会跟着换歌词。'),
         ('3', '先点「读取当前歌曲歌词」，再点「开始」',
          '读取可能需要几秒钟。如果歌词框收起来了，可以点「展开歌词文本」查看。等歌词出现后，点「开始」，桌面上的歌词就会跟着歌声走。想暂时收起歌词，点「停止」即可。'),
         ('提醒', '想收起窗口继续出词，还是想完全退出？',
          '屏幕右下角、时间旁边那排小图标叫「系统托盘」。点旁边的 ^ 小箭头，还能看到收起来的图标。\n'
          '想收起主窗口、保留桌面歌词，可以先勾选「关闭按钮改为隐藏到托盘」，再点窗口右上角的 ×。如果没有勾选，点 × 可能会直接退出。\n'
          '想完全关闭提词器，可以在系统托盘里右键点提词器图标，再选「退出」。'),
     )),
    ('② 调外观与歌词快慢',
     '可以边听边调。每次试着改一项，听两句，看看哪种效果更适合你。',
     (
         ('1', '歌词慢了加，快了减',
          '点「高级」（有的界面叫「设置」），或在顶部搜索框输入「同步与输出」。找到正在用的播放器那一行。\n'
          '歌词比歌声晚出现，可以往正数调，试试 +200 ms。歌词比歌声早出现，可以往负数调，试试 -200 ms。ms 是毫秒，500 ms 就是半秒。每个播放器的设置互不影响，填回 0 就能取消微调。'),
         ('2', '换字号、颜色和描边',
          '打开「字幕」（有的界面叫「外观」）。字太小就把字号调大，点颜色块换字色。白字碰到浅色画面看不清？把描边调深、加粗一点，给字加一圈深色边。'),
         ('3', '把下载的字体存成一套常用样式',
          '点「管理字体」→「已导入字体文件」→「导入字体」，选择电脑里以 .ttf 或 .otf 结尾的字体文件。回到「字幕」选中它，调好字号和颜色。\n'
          '再进「管理字体」→「命名字体」→「新建命名字体」，取个好记的名字并保存。下次选这个名字，点「一键应用」即可切换。'),
         ('4', '想每首歌都换个样子？',
          '勾选「每首歌安全随机颜色」或「每首歌安全随机字体」。点「随机范围…」，可以只从喜欢的颜色或指定字体里挑。想固定样式就取消随机。'),
         ('5', '看双语、点网页和玩游戏',
          '勾选「原歌词 + 翻译（双语）」。有译文的歌会多显示一行。只有原文时，可换个歌词源再读一次。\n'
          '桌面歌词默认支持鼠标点击穿透。直接点文字下面的网页按钮或游戏画面就行，不需要先关歌词。'),
         ('6', '录屏时，决定要不要录进歌词',
          '在「同步与输出」找「歌词输出」。日常看歌词选「普通 Overlay」（文字浮在桌面上）。用录屏或直播软件 OBS 单独录歌词，选「OBS 独立输出」，再到 OBS 添加「窗口采集」，选择「LimbusLyric OBS Lyrics」。\n'
          '不想把歌词录进去，选「捕获排除」。部分录屏软件不支持，正式录制前先试录几秒。'),
     )),
    ('③ 常见问题急救箱',
     '可以从和你遇到的情况最接近的一条看起。下面列出了几个可以试试的办法。',
     (
         ('1', '搜不到歌词，或找到了同名的另一首歌？',
          '歌曲播放时，可以在「播放」页勾选「混合词源」，再点「读取当前歌曲歌词」。如果找到的是另一个版本，也可以换一个「歌词源」试试。\n'
          '有自己的歌词也能用。点「展开歌词文本」，粘贴带时间的歌词，例如「[00:12.00]第一句」表示第 12 秒唱这一句。这种格式叫 LRC。点「开始」即可，也可以点「导入歌词文件」选择电脑里的文件。'),
         ('2', '切歌了，桌面上还是上一首？',
          '新歌开始播放后，可以看看「播放」页的「播放器」是否和正在放歌的软件一致，再确认「自动读词」已勾选。如果之前点过「停止」，再点一次「开始」就能恢复。也可以点「读取当前歌曲歌词」手动刷新。'),
         ('3', '点了右上角 ×，怎么还在出词？',
          '主窗口可能已经收到了系统托盘里。它在屏幕右下角，紧挨着时间。点 ^ 小箭头展开图标，右键点提词器图标，选「退出」就能完全关闭。只想暂时不显示歌词，可以在提词器里点「停止」。'),
         ('4', '换了屏幕，歌词被切掉一半或挡住任务栏？',
          '先在电脑上接好要用的屏幕。回提词器，搜索「一键校准」，点「读取设备屏幕设置（一键校准）」，保持「边缘防裁切保护」勾选。任务栏就是屏幕上放开始菜单和时间的那一条。'),
         ('5', '怎么更新，原来调好的设置会丢吗？',
          '在「设置」（或「高级」）找到「更新」卡片，点「检查更新」。看到新版后点「下载并安装」。确认窗口会告诉你接下来是自动更新还是打开安装向导。自动更新会在原目录安装，完成后重新打开提词器。个人设置和歌词库单独保存，正常覆盖安装会保留它们。'),
         ('反馈', '还需要帮助吗？',
          '如果以上步骤还没解决问题，可以点窗口底部的「提交反馈」，或切到第 ⑤ 页。写下你遇到的情况，看看下方识别的设备信息，再点「直接提交到官网」就能发给作者。'),
     )),
    ('④ 超级模式插件 · 安装与更新',
     '这一页介绍开源播放器 SPlayer-Next 的用法。如果你平时用网易云、QQ音乐或酷狗听歌，可以直接看第 ① 页，无需安装插件。',
     (
         ('先看', '两个插件，只有一个需要你手动导入',
          '插件是给播放器加功能的小文件。联动桥接插件 limbus-lyric-bridge.js 负责把歌词送到提词器。请先点「导出插件」，再手动导入一次。\n'
          'AI 音乐助手插件 limbus-ai-assistant.js 负责智能乐评和翻译。切到 SPlayer-Next 后，提词器会自动装到播放器的插件目录，不用自己找文件夹。'),
         ('1', '打开 SPlayer-Next，允许提词器读取播放进度',
          '在 SPlayer-Next 点「设置」→「外部 API」，打开这个开关，让提词器能读取这台电脑上的播放进度。端口（连接用的号码）保持默认的 14558 即可，「允许局域网访问」可以保持关闭。'),
         ('2', '回提词器，点「导出插件」',
          '在「播放」页把「播放器」选成「SPlayer-Next」，点顶部卡片的「导出插件」。电脑会打开文件夹并选中 limbus-lyric-bridge.js。可以先留着这个窗口，下一步找文件时会方便些。提词器也会自动检查并安装 AI 音乐助手。'),
         ('3', '回 SPlayer-Next，导入刚才那个文件',
          '点「设置」→「插件管理」→「导入本地插件」。找到刚才打开的文件夹，选 limbus-lyric-bridge.js，点「打开」。确认「LimbusLyric 巴士提词器直连」旁边的开关已打开。'),
         ('4', '彻底重启 SPlayer-Next，让新插件生效',
          '点右上角的 × 有时只会收起窗口，播放器仍在后台运行。新插件需要等播放器完全退出、再打开时才会加载。\n'
          '在屏幕右下角时间旁边找到 SPlayer-Next 图标。如果没看到，可以点 ^ 小箭头展开。右键点图标，选择「退出」。等 2 秒，重新打开 SPlayer-Next，放一首歌。看到提词器顶部显示「● 播放中」，就表示连接成功了。'),
         ('更新', '插件怎么更新？',
          '无论用独立安装包还是整合包，升级提词器后，AI 音乐助手都会在后台自动更新。如果你修改过插件或已装了更高版本，提词器会保留现有版本。更新完成后，按第 4 步退出并重新打开 SPlayer-Next。\n'
          '如果更新说明提到联动桥接插件有新版，可以再点一次「导出插件」，到 SPlayer-Next「设置」→「插件管理」→「导入本地插件」，重新导入 limbus-lyric-bridge.js 覆盖旧版，再按第 4 步重启。\n'
          '回「插件管理」核对两个插件的版本号。本版随附「LimbusLyric 巴士提词器直连」1.2.0 和「LimbusLyric AI 音乐助手」1.5.1。'),
         ('可选', '想用 AI 写乐评或翻译歌词？',
          '在 SPlayer-Next 点「插件管理」→「LimbusLyric AI 音乐助手」→「设置」。照着服务商给你的资料，填「API 地址」（服务网址）、「模型」（模型名）和「API Key」（个人密钥，请勿发给别人）。要测试 AI 模型连接，拨动「一键测试 AI 连通性（切换即测）」。只听歌可以跳过。'),
         ('可选', '让翻译好的双语歌词回到播放器',
          '点下方「复制本地歌词库路径」。回 SPlayer-Next 点「设置」→「歌词设置」→「启用本地歌词库」→「配置」→「添加目录」。在文件夹地址栏按 Ctrl + V 粘贴，按回车后选中该文件夹。\n'
          '默认位置是 %LOCALAPPDATA%\\LimbusLyric\\splayer_lyrics。复制按钮会填好你这台电脑的完整路径。'),
     )),
)


def _feedback_button_qss(*selectors):
    def targets(state):
        return ', '.join(selector + ':enabled' + state for selector in selectors)

    return f"""
    {targets('')} {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #d96b43, stop:1 #c84b6b);
        color: #fffaf5; border: 1px solid #f7c59f; border-radius: 7px;
        font-size: 13px; font-weight: bold; padding: 5px 11px;
    }}
    {targets(':hover')} {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #ee8050, stop:1 #df5c79);
        border-color: #ffe0b9;
    }}
    {targets(':pressed')} {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #b55232, stop:1 #a23c58);
        border-color: #e7a481;
    }}
    """


_BEGINNER_GUIDE_QSS = (_SYNC_COMPARE_QSS.replace('extSyncModeCompareDialog', 'extBeginnerGuideDialog')
                       .replace('compareViewport', 'guideViewport').replace('compareBody', 'guideBody')) + """
QDialog#extBeginnerGuideDialog QTabWidget::pane { border: none; background: transparent; }
QDialog#extBeginnerGuideDialog QTabBar::tab {
    color: #d6c9cd; background: #28252e; padding: 9px 8px; margin-right: 3px;
    border-radius: 7px; font-size: 13px;
}
QDialog#extBeginnerGuideDialog QTabBar::tab:hover { background: #44313c; }
QDialog#extBeginnerGuideDialog QTabBar::tab:selected { background: #915b69; color: #fff8f6; }
QDialog#extBeginnerGuideDialog QFrame#guideCard {
    border: 1px solid #403640; border-radius: 11px; background: #25232b;
}
QDialog#extBeginnerGuideDialog QLabel#guideIntro {
    background: #402b36; border: 1px solid #875664; border-radius: 9px;
    padding: 11px 13px; color: #ffe5e5; font-size: 15px; font-weight: bold;
}
QDialog#extBeginnerGuideDialog QLabel#guideNumber {
    background: #714654; color: #ffe1e5; font-size: 14px; border-radius: 9px; font-weight: bold;
}
QDialog#extBeginnerGuideDialog QLabel#guideHeading { font-size: 16px; color: #f9c8ce; font-weight: bold; }
QDialog#extBeginnerGuideDialog QLabel#guideText,
QDialog#extBeginnerGuideDialog QCheckBox#guideFeedbackAttachLog,
QDialog#extBeginnerGuideDialog QLabel#guideFeedbackLogSummary,
QDialog#extBeginnerGuideDialog QLabel#guideFeedbackStatus { font-size: 15px; color: #eee7e6; }
QDialog#extBeginnerGuideDialog QLabel#guideHint { color: #d6b3bc; font-size: 13px; }
QDialog#extBeginnerGuideDialog QPlainTextEdit, QDialog#extBeginnerGuideDialog QLineEdit,
QDialog#extBeginnerGuideDialog QComboBox {
    background: #211e26; color: #f3ece9; padding: 6px; font-size: 14px;
    border: 1px solid #66505d; border-radius: 7px; selection-background-color: #885467;
}
QDialog#extBeginnerGuideDialog QPlainTextEdit#guideFeedbackPreview { color: #dfcbd2; font-size: 13px; }
QDialog#extBeginnerGuideDialog QPushButton:disabled { color: #999097; }
""" + _feedback_button_qss(
    'QDialog#extBeginnerGuideDialog QPushButton#beginnerGuideFeedbackBtn',
    'QDialog#extBeginnerGuideDialog QPushButton#guideFeedbackSubmit')


# Feedback uses only the public display names below. Never serialize process
# records, arbitrary combo text, screen names or the bridge's track snapshot.
_FEEDBACK_PLAYERS = {
    'cloudmusic.exe': '网易云音乐', 'qqmusic.exe': 'QQ音乐',
    'kugou.exe': '酷狗音乐', 'kgmusic.exe': '酷狗音乐',
    'splayer-next.exe': 'SPlayer-Next', 'splayer.exe': 'SPlayer-Next',
    'spotify.exe': 'Spotify', 'applemusic.exe': 'Apple Music',
    'foobar2000.exe': 'foobar2000', 'musicbee.exe': 'MusicBee',
    'lx-music-desktop.exe': '落雪音乐', 'kuwomusic.exe': '酷我音乐',
}
_FEEDBACK_CATEGORIES = ('问题反馈', '歌词与同步', '超级模式与插件', '功能建议', '教程改进')
_FEEDBACK_FIELDS = {'platform': 60, 'category': 40, 'version': 32,
                    'env': 80, 'content': 2000, 'contact': 80}
_FEEDBACK_TAB_TITLE = '⑤ 提交反馈'


def _feedback_process_names():
    """Windows process snapshot, without opening processes or launching a console."""
    if os.name != 'nt':
        return
    import ctypes as c
    from ctypes import wintypes as w

    class ProcessEntry(c.Structure):
        _fields_ = [('dwSize', w.DWORD), ('cntUsage', w.DWORD), ('pid', w.DWORD),
                    ('heap', c.c_size_t), ('module', w.DWORD), ('threads', w.DWORD),
                    ('parent', w.DWORD), ('priority', w.LONG), ('flags', w.DWORD),
                    ('exe', w.WCHAR * 260)]

    kernel = c.WinDLL('kernel32', use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes, snapshot.restype = (w.DWORD, w.DWORD), w.HANDLE
    first, following = kernel.Process32FirstW, kernel.Process32NextW
    for func in (first, following):
        func.argtypes, func.restype = (w.HANDLE, c.POINTER(ProcessEntry)), w.BOOL
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    handle = snapshot(0x02, 0)  # TH32CS_SNAPPROCESS
    if handle in (None, c.c_void_p(-1).value):
        raise c.WinError(c.get_last_error())
    try:
        entry = ProcessEntry()
        entry.dwSize = c.sizeof(entry)
        ok = first(handle, c.byref(entry))
        while ok:
            if entry.exe.casefold() in _FEEDBACK_PLAYERS:
                yield entry.exe
            ok = following(handle, c.byref(entry))
    finally:
        kernel.CloseHandle(handle)


def _collect_feedback_environment(panel):
    """Collect a small, allowlisted preview on the GUI thread, on demand only."""
    import platform

    def combo(name, allowed, fallback):
        control = getattr(panel, name, None)
        value = control.currentText().strip() if control is not None else ''
        return value if value in allowed else fallback

    def checked(control):
        if control is None:
            return '未识别'
        return '开启' if control.isChecked() else '关闭'

    windows = 'Windows'
    if hasattr(sys, 'getwindowsversion'):
        win = sys.getwindowsversion()
        major = 11 if win.major == 10 and win.build >= 22000 else win.major
        windows = f'Win{major} {win.build}'
    machine = platform.machine().upper()
    if machine not in ('AMD64', 'X86_64', 'X86', 'I386', 'I686', 'ARM64', 'AARCH64', 'ARM'):
        machine = '未知架构'
    display = '屏幕未识别'
    try:
        screen = read_device_screen_metrics(panel)
        if screen:
            _, _, width, height = screen['geom']
            ratio = float(screen.get('dpr') or 1)
            display = f'{round(width * ratio)}x{round(height * ratio)}@{int(screen["scale_pct"])}%'
            if screen.get('hz'):
                display += f' {float(screen["hz"]):.1f} Hz'
    except (KeyError, ValueError, TypeError, RuntimeError, OSError, AttributeError, OverflowError):
        pass
    player = combo('player_combo', set(_FEEDBACK_PLAYERS.values()) | {'通用媒体会话（SMTC）'}, '其他播放器')
    source = combo('source_combo', ('网易云', '网易云音乐', 'QQ音乐', '酷狗', '酷狗音乐'), '其他词源')
    try:
        direct = splayer_direct_status()
        mode = '超级模式' if _splayer_is_super_mode(panel, direct) else '普通模式'
        online = '在线' if direct.get('online') else '离线'
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        mode = online = '未识别'
    auto = checked(getattr(panel, 'auto_track_check', None))
    mixed_check = _MIXED.get('check') if _deref(_MIXED.get('panel')) is panel else None
    mixed = checked(mixed_check) if mixed_check is not None else ('开启' if mixed_enabled() else '关闭')
    running = set()
    try:
        for exe in _feedback_process_names():
            name = _FEEDBACK_PLAYERS.get(exe.casefold())
            if name:
                running.add(name)
        players = '、'.join(sorted(running)) or '未检测到常见音乐播放器'
    except (OSError, AttributeError):
        players = '、'.join(sorted(running)) or '暂时无法读取'
    summary = f'{windows} | {display.split()[0]} | {mode} | {player}'[:80]
    details = '\n'.join((
        '【设备与播放器信息】',
        f'系统：{windows} · {machine}',
        f'屏幕：{display}',
        f'提词器：v{PROJECT_RELEASE_VERSION} · 扩展 {EXT_VERSION}',
        f'模式：{mode} · 播放器：{player}',
        f'歌词源：{source} · 混合词源：{mixed} · 自动读词：{auto}',
        f'SPlayer 直连：{online}',
        f'正在运行：{players}',
    ))
    return {'env_short': summary, 'detail_text': details}


_FEEDBACK_LOG_LIMIT = 160 * 1024
_FEEDBACK_ATTACHMENT_LIMIT = 240 * 1024
_FEEDBACK_LOG_FIELDS = {'log_gzip_b64': 190000, 'log_summary': 160}
_FEEDBACK_NOISE = re.compile(
    r'媒体同步诊断|音频响应字符诊断|H51分行字体与字号|字幕位置诊断|H59中央走廊约束|'
    r'H61稳定出生布局|歌词行节奏诊断|H95F10F17材质颜色诊断|桌面渲染性能|H95F5字幕活动区域约束|对齐诊断')
_FEEDBACK_ERROR = re.compile(
    r'Windows fatal exception|Traceback|File\s+"|error|exception|warn(?:ing)?\b|critical|失败|异常|崩溃|超时|拒绝|回退|空白', re.I)
_FEEDBACK_EVENT = re.compile(r'更新|升级|安装|SPlayer\s*(?:直连|直推)', re.I)
_FEEDBACK_SECRET = re.compile(
    r'''(?ix)((?:authorization|(?:set-)?cookie|(?:x[-_])?api[-_]?key|'''
    r'''(?:access[-_]?|refresh[-_]?|auth[-_]?)?token|password|passwd|secret)["']?[ \t]*[:=][ \t]*)'''
    r'''[^\r\n]*''')
_FEEDBACK_USER_DIR = re.compile(r'''(?i)(?:[a-z]:)?[\\/]+Users[\\/]+[^\\/\r\n"':|,;<>]+''')


def _redact_feedback_log_text(text):
    """Mask before trimming so a cut cannot expose the end of a secret."""
    home = os.path.expanduser('~').rstrip('\\/')
    if home and home != '~':
        pattern = r'[\\/]+'.join(re.escape(part) for part in re.split(r'[\\/]+', home))
        text = re.sub(pattern + r'(?=[\\/\s"\x27|,;)]|$)', lambda _: r'C:\Users\<USER>', text, flags=re.I)
    text = _FEEDBACK_USER_DIR.sub(lambda _: r'C:\Users\<USER>', text)
    text = _FEEDBACK_SECRET.sub(r'\1<REDACTED>', text)
    text = re.sub(r'(?i)\bBearer[ \t]+[^\s|,;"\x27]+', 'Bearer <REDACTED>', text)
    return re.sub(r'(?i)(?<![a-z0-9])sk-[a-z0-9_.-]+', '<REDACTED>', text)


def _feedback_log_lines(path, *, glyph=False):
    """Bound disk reads and discard partial lines on either side of a skipped region."""
    head, tail = 64 * 1024, 8 * 1024 * 1024
    try:
        if path.is_symlink() or not path.is_file():
            return []
        with path.open('rb') as stream:
            size = os.fstat(stream.fileno()).st_size
            if glyph:
                stream.seek(max(0, size - head))
                raw = stream.read(head)
                if size > head:
                    raw = raw.partition(b'\n')[2]
            elif size > head + tail:
                start = stream.read(head).rpartition(b'\n')[0]
                stream.seek(size - tail)
                raw = start + '\n[... 大文件中段已省略 ...]\n'.encode() + stream.read(tail).partition(b'\n')[2]
            else:
                raw = stream.read(size)
        return raw.decode('utf-8-sig', errors='replace').splitlines()
    except (OSError, ValueError):
        return []


def _feedback_fold_lines(lines):
    """Collapse diagnostic bursts, keeping their first and last samples."""
    count, last = 0, ''
    for line in lines:
        if _FEEDBACK_NOISE.search(line) and not (_FEEDBACK_ERROR.search(line) or _FEEDBACK_EVENT.search(line)):
            if not count:
                yield line
            count += 1
            last = line
            continue
        if count > 2:
            yield f'[... 已折叠 {count - 2} 条高频诊断日志 ...]'
        if count > 1:
            yield last
        count = 0
        yield line
    if count > 2:
        yield f'[... 已折叠 {count - 2} 条高频诊断日志 ...]'
    if count > 1:
        yield last


def _feedback_log_excerpt(raw, limit):
    if len(raw) <= limit:
        return raw
    marker = '\n[... 中段已省略 ...]\n'.encode()
    available = limit - len(marker)
    if available < 3:
        return b''
    front = available // 3
    return (raw[:front].decode('utf-8', 'ignore').encode() + marker
            + raw[-(available - front):].decode('utf-8', 'ignore').encode())


def _collect_feedback_daily_logs(today=None, config_root=None):
    """Return a local snapshot. No Qt, network, or writes to the original logs."""
    import gzip
    from datetime import date
    from pathlib import Path

    day = today or date.today()
    stamp = day.strftime('%Y-%m-%d') if hasattr(day, 'strftime') else date.fromisoformat(str(day)).isoformat()
    root = Path(config_root or _config_root())
    files, sections = [], []

    def section(kind, name, lines):
        if not lines:
            return
        text = _redact_feedback_log_text(f'\n=== {name} ===\n' + '\n'.join(lines) + '\n')
        sections.append((kind, text.encode('utf-8', 'replace')))

    try:
        folder = root / 'logs'
        paths = [] if folder.is_symlink() else sorted(folder.glob('LimbusLyric_' + stamp.replace('-', '') + '-*.log'))
    except OSError:
        paths = []
    latest = None
    # Find the newest readable session; an empty file must not steal its tail.
    while paths:
        path = paths.pop()
        lines = _feedback_log_lines(path)
        if lines:
            latest = (path, lines)
            break
    if latest:
        for path in paths + [latest[0]]:
            lines = latest[1] if path == latest[0] else _feedback_log_lines(path)
            if not lines:
                continue
            files.append(path.name)
            split = max(25, len(lines) - 120) if path == latest[0] else len(lines)
            section('head', path.name, lines[:25])
            section('body', path.name + ' · 运行', list(_feedback_fold_lines(lines[25:split])))
            section('tail', path.name + ' · 最近', lines[split:])

    for name in ('ext_manager.log.1', 'ext_manager.log'):
        lines = [line for line in _feedback_log_lines(root / name) if line.startswith(stamp + ' ')]
        if lines:
            files.append(name)
            section('body', name, list(_feedback_fold_lines(lines[:-60])))
            section('ext', name + ' · 最近', lines[-60:])
    glyph = root / 'fast_glyph.log'
    try:
        if not glyph.is_symlink() and date.fromtimestamp(glyph.stat().st_mtime).isoformat() == stamp:
            lines = _feedback_log_lines(glyph, glyph=True)[-15:]
            if lines:
                files.append(glyph.name)
                section('glyph', glyph.name, lines)
    except (OSError, OverflowError, ValueError):
        pass

    result = dict(date=stamp, files=files, text='', gzip_b64='', raw_bytes=0, gz_bytes=0,
                  summary='今天还没有可附带的排障日志，可以直接提交反馈。', has_log=False)
    if not sections:
        return result

    def fit(limit):
        if sum(len(data) for _, data in sections) <= limit:
            return b''.join(data for _, data in sections)
        marker = '[... 日志较长，部分内容已省略 ...]\n'.encode()
        # Reserve space for the newest context and each session's startup. Use
        # remaining space for errors before routine events, in original order.
        room = limit - len(marker)
        kept = [b''] * len(sections)
        for kind, percent in (('tail', 45), ('head', 12), ('ext', 23), ('glyph', 3)):
            indices = [i for i, (key, _) in enumerate(sections) if key == kind]
            quota = limit * percent // 100 // max(1, len(indices))
            for i in indices:
                kept[i] = _feedback_log_excerpt(sections[i][1], quota)
                room -= len(kept[i])
        bodies = [(i, data) for i, (kind, data) in enumerate(sections) if kind == 'body']
        if sum(len(data) for _, data in bodies) > room:
            # Filter across all sessions before sharing the remaining space.
            # A long diagnostic burst in one session mustn't crowd out a crash in another.
            for pattern in (_FEEDBACK_EVENT, None):
                filtered = []
                for i, data in bodies:
                    lines = data.decode().splitlines()
                    selected = [line for line in lines[2:] if _FEEDBACK_ERROR.search(line)
                                or (pattern and pattern.search(line))]
                    if selected:
                        filtered.append((i, '\n'.join(lines[:2] + selected + ['']).encode()))
                if filtered:
                    bodies = filtered
                if sum(len(data) for _, data in bodies) <= room:
                    break
        for remaining, (i, data) in enumerate(sorted(bodies, key=lambda pair: len(pair[1]))):
            kept[i] = _feedback_log_excerpt(data, room // (len(bodies) - remaining))
            room -= len(kept[i])
        return marker + b''.join(kept)

    budget = _FEEDBACK_LOG_LIMIT
    while True:
        raw = fit(budget)
        compressed = gzip.compress(raw, compresslevel=6, mtime=0)
        encoded = base64.b64encode(compressed).decode('ascii')
        if len(encoded) <= 180 * 1024:
            break
        budget = budget * 4 // 5
    summary = (f'{stamp} · {len(files)} 个文件 · 精简后 {len(raw) / 1024:.1f} KB'
               f' · 压缩后 {len(compressed) / 1024:.1f} KB')
    result.update(text=raw.decode(), gzip_b64=encoded, raw_bytes=len(raw), gz_bytes=len(compressed),
                  summary=summary, has_log=True)
    return result


def _feedback_bytes(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def _build_feedback_payload(user_content, category, contact, environment, log_bundle=None):
    text = user_content.strip()
    if len(text) < 4:
        raise ValueError('请再写一点，反馈内容至少需要 4 个字。')
    payload = {'platform': 'Windows PC（内置反馈）', 'category': category[:40],
               'version': ('v' + PROJECT_RELEASE_VERSION)[:32],
               'env': environment['env_short'][:80], 'contact': contact.strip()[:80],
               'content': ''}
    attachment = (log_bundle or {}).get('gzip_b64')
    if attachment:
        if not isinstance(attachment, str) or len(attachment) > _FEEDBACK_LOG_FIELDS['log_gzip_b64']:
            raise ValueError('日志附件过大或格式不正确，请重新扫描或取消勾选后再提交。')
        payload.update(log_gzip_b64=attachment, log_summary=str(log_bundle.get('summary') or '')[:160])
    limit = _FEEDBACK_ATTACHMENT_LIMIT if attachment else 8192
    # Bound the exact UTF-8 JSON we send, including escaping. Diagnostics are
    # the suffix, so they always give way to the user's message first.
    combined = (text[:2000] + '\n\n' + environment['detail_text'])[:2000]
    payload['content'] = combined.rstrip()
    if len(_feedback_bytes(payload)) > limit:
        if attachment:
            raise ValueError('反馈附件过大，请重新扫描或取消勾选后再提交。')
        low, high = 0, len(combined)
        while low < high:
            mid = (low + high + 1) // 2
            payload['content'] = combined[:mid]
            if len(_feedback_bytes(payload)) <= limit:
                low = mid
            else:
                high = mid - 1
        payload['content'] = combined[:low].rstrip()
    return payload


def _submit_builtin_feedback(payload, request_post=None):
    """Send one prevalidated snapshot. No Qt objects or retries in this worker."""
    attached = bool(payload.get('log_gzip_b64'))
    limits = {**_FEEDBACK_FIELDS, **_FEEDBACK_LOG_FIELDS} if attached else _FEEDBACK_FIELDS
    if (not _FEEDBACK_FIELDS.keys() <= payload.keys() <= limits.keys() or
            any(not isinstance(v, str) or len(v) > limits[k] for k, v in payload.items())):
        return {'ok': False, 'error': '反馈字段格式或长度不合要求，请检查后再试。'}
    if len(payload['content'].strip()) < 4:
        return {'ok': False, 'error': '反馈内容至少需要 4 个字。'}
    data = _feedback_bytes(payload)
    if len(data) > (_FEEDBACK_ATTACHMENT_LIMIT if attached else 8192):
        return {'ok': False, 'error': '反馈内容较长，请精简后再提交。'}
    try:
        if request_post is None:
            import requests
            request_post = requests.post
        response = request_post(PROJECT_FEEDBACK_API_URL, data=data,
                                headers={'User-Agent': 'LimbusLyric-' + PROJECT_RELEASE_VERSION,
                                         'Content-Type': 'application/json; charset=utf-8'},
                                timeout=(5, 18), allow_redirects=False)
        result = response.json()
        if isinstance(result, dict):
            if response.status_code == 200 and result.get('ok') is True and type(result.get('id')) is int:
                return {'ok': True, 'id': result['id']}
            error = result.get('error')
            if isinstance(error, str) and error.strip():
                return {'ok': False, 'error': error.strip()[:300]}
        return {'ok': False, 'error': '暂时无法确认提交结果，请稍后再试。'}
    except Exception:
        return {'ok': False, 'error': '暂时无法连接官网，内容已保留。可以稍后再试，或打开官网反馈页。'}


def _feedback_worker(payload, replies):
    try:
        result = _submit_builtin_feedback(payload)
        result = dict(result, attached=bool(payload.get('log_gzip_b64')))
    except Exception:
        result = {'ok': False, 'error': '暂时无法提交，内容已保留，请稍后再试。'}
    replies.put(result)


def _feedback_scan_worker(replies):
    try:
        bundle = _collect_feedback_daily_logs()
    except Exception:
        bundle = {'has_log': False, 'summary': '暂时无法读取日志，可以重新扫描或直接提交反馈。'}
    replies.put(bundle)


def _add_feedback_tab(panel, dialog, tabs, label):
    import queue
    q = _qt()
    W, Qt = q['QtWidgets'], q['Qt']
    page = W.QScrollArea(tabs)
    page.setWidgetResizable(True)
    page.setFrameShape(W.QFrame.NoFrame)
    page.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    page.viewport().setObjectName('guideViewport')
    body = W.QWidget()
    body.setObjectName('guideBody')
    column = W.QVBoxLayout(body)
    column.setContentsMargins(0, 10, 8, 4)
    column.setSpacing(8)
    column.addWidget(label('guideIntro',
        '这里会自动识别设备和播放器，默认附带今日排障日志。日志会隐藏用户目录中的系统用户名、个人主目录路径和常见密钥，仍可能包含歌名或文件名。'
        '你可以先查看日志，也可以取消勾选。只有点击「直接提交到官网」后才会发送。'))
    row = W.QHBoxLayout()
    row.addWidget(label('guideHeading', '随反馈发送的设备信息'), 1)
    scan = W.QPushButton('重新扫描')
    scan.setObjectName('guideFeedbackRescan')
    row.addWidget(scan)
    column.addLayout(row)
    preview = W.QPlainTextEdit()
    preview.setObjectName('guideFeedbackPreview')
    preview.setReadOnly(True)
    preview.setMinimumHeight(158)
    column.addWidget(preview)
    attach = W.QCheckBox('自动附带今日排障日志（已脱敏，方便作者定位问题）')
    attach.setObjectName('guideFeedbackAttachLog')
    attach.setChecked(True)
    column.addWidget(attach)
    log_row = W.QHBoxLayout()
    summary = label('guideText', '')
    summary.setObjectName('guideFeedbackLogSummary')
    log_row.addWidget(summary, 1)
    view = W.QPushButton('查看今日日志')
    view.setObjectName('guideFeedbackViewLog')
    view.setAutoDefault(False)
    view.setEnabled(False)
    log_row.addWidget(view)
    column.addLayout(log_row)
    fields = W.QHBoxLayout()
    fields.addWidget(label('guideText', '分类'))
    category = W.QComboBox()
    category.setObjectName('guideFeedbackCategory')
    category.addItems(_FEEDBACK_CATEGORIES)
    fields.addWidget(category)
    fields.addWidget(label('guideText', '联系方式'))
    contact = W.QLineEdit()
    contact.setObjectName('guideFeedbackContact')
    contact.setMaxLength(80)
    contact.setPlaceholderText('选填，QQ 或邮箱')
    fields.addWidget(contact, 1)
    column.addLayout(fields)
    editor = W.QPlainTextEdit()
    editor.setObjectName('guideFeedbackContent')
    editor.setMinimumHeight(106)
    editor.setTabChangesFocus(True)
    editor.setPlaceholderText('可以写下你遇到的情况，或希望改进的地方（至少 4 个字）。请不要填写密码或密钥。')
    column.addWidget(editor, 1)
    meter = label('guideHint', '')
    column.addWidget(meter)
    actions = W.QHBoxLayout()
    send = W.QPushButton('直接提交到官网')
    send.setObjectName('guideFeedbackSubmit')
    website = W.QPushButton('打开官网反馈页')
    website.setObjectName('guideFeedbackWebsite')
    for button in (scan, send, website):
        button.setAutoDefault(False)
    actions.addWidget(send)
    actions.addStretch(1)
    actions.addWidget(website)
    column.addLayout(actions)
    status = label('guideText', '')
    status.setObjectName('guideFeedbackStatus')
    column.addWidget(status)
    page.setWidget(body)
    index = tabs.addTab(page, _FEEDBACK_TAB_TITLE)
    environment = {}
    replies = queue.SimpleQueue()
    timer = q['QtCore'].QTimer(dialog)
    timer.setObjectName('guideFeedbackPoll')
    timer.setInterval(80)
    dialog.finished.connect(timer.stop)

    log_bundle = {}
    scans = queue.SimpleQueue()
    scan_timer = q['QtCore'].QTimer(dialog)
    scan_timer.setObjectName('guideFeedbackLogPoll')
    scan_timer.setInterval(80)
    dialog.finished.connect(scan_timer.stop)

    def scan_ready():
        try:
            bundle = scans.get_nowait()
        except queue.Empty:
            return
        scan_timer.stop()
        log_bundle.update(bundle)
        summary.setText(bundle['summary'])
        view.setEnabled(bool(bundle.get('has_log')))
        scan.setEnabled(True)
        send.setEnabled(True)

    def rescan():
        if scan_timer.isActive() or timer.isActive():
            return
        environment.update(_collect_feedback_environment(panel))
        preview.setPlainText(environment['detail_text'])
        log_bundle.clear()
        summary.setText('正在本机整理今日排障日志…')
        for control in (view, scan, send):
            control.setEnabled(False)
        try:
            threading.Thread(target=_feedback_scan_worker, args=(scans,),
                             name='LimbusLyric-FeedbackLogs', daemon=True).start()
            scan_timer.start()
        except RuntimeError:
            scans.put({'summary': '暂时无法读取日志，可以直接提交反馈。'})
            scan_ready()

    def view_log():
        text = log_bundle.get('text')
        if not text:
            return
        viewer = W.QDialog(dialog)
        viewer.setObjectName('guideFeedbackLogDialog')
        viewer.setWindowTitle('今日排障日志（已脱敏）')
        viewer.resize(720, 500)
        layout = W.QVBoxLayout(viewer)
        contents = W.QPlainTextEdit()
        contents.setObjectName('guideFeedbackLogText')
        contents.setReadOnly(True)
        contents.setLineWrapMode(W.QPlainTextEdit.NoWrap)
        contents.setPlainText(text)
        layout.addWidget(contents)
        buttons = W.QHBoxLayout()
        buttons.addStretch()
        copy = W.QPushButton('复制日志')
        copy.setObjectName('guideFeedbackCopyLog')
        copy.clicked.connect(_safe_slot(lambda: W.QApplication.clipboard().setText(text)))
        buttons.addWidget(copy)
        close = W.QPushButton('关闭')
        close.clicked.connect(viewer.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        viewer.exec_()
        viewer.deleteLater()

    def activate():
        if not environment:
            rescan()
        editor.setFocus(Qt.OtherFocusReason)
        page.ensureWidgetVisible(editor)

    def count_text():
        size = len(editor.toPlainText().strip())
        meter.setText(f'已输入 {size} 字。正文和设备信息共限 2000 字，优先保留正文。')

    def notify(text):
        status.setText(text)
        page.ensureWidgetVisible(status)

    def busy(value):
        for control in (send, category, contact, scan, attach):
            control.setEnabled(not value)
        view.setEnabled(not value and bool(log_bundle.get('has_log')))
        editor.setReadOnly(value)

    def poll():
        try:
            result = replies.get_nowait()
        except queue.Empty:
            return
        timer.stop()
        busy(False)
        if result['ok']:
            editor.clear()
            note = '已附带今日脱敏日志' if result['attached'] else '未附带日志'
            notify(f"谢谢你的反馈！已提交成功（{note}），反馈编号 #{result['id']}。")
        else:
            notify(result['error'])

    def submit():
        if timer.isActive() or scan_timer.isActive():
            return
        user_content = editor.toPlainText().strip()
        try:
            if (attach.isChecked() and log_bundle.get('has_log') and
                    log_bundle.get('date') != time.strftime('%Y-%m-%d')):
                notify('日期已变化，请点「重新扫描」查看今天的日志，或取消勾选后提交。')
                return
            payload = _build_feedback_payload(user_content, category.currentText(), contact.text(), environment,
                                              log_bundle if attach.isChecked() else None)
        except ValueError as exc:
            notify(str(exc))
            return
        # Don't silently discard part of a user's draft and then clear it on success.
        if not payload['content'].startswith(user_content):
            notify('这段文字超过了提交长度限制。内容已保留，可以精简后再提交。')
            return
        busy(True)
        notify('正在提交，请稍候…')
        try:
            threading.Thread(target=_feedback_worker, args=(payload, replies),
                             name='LimbusLyric-Feedback', daemon=True).start()
            timer.start()
        except RuntimeError:
            busy(False)
            notify('暂时无法提交，内容已保留，请稍后再试。')

    def open_page():
        if not q['QtGui'].QDesktopServices.openUrl(q['QtCore'].QUrl(PROJECT_FEEDBACK_PAGE_URL)):
            notify('未能打开浏览器，可以复制网址访问：\n' + PROJECT_FEEDBACK_PAGE_URL)

    scan.clicked.connect(_safe_slot(rescan))
    scan_timer.timeout.connect(_safe_slot(scan_ready))
    view.clicked.connect(_safe_slot(view_log))
    send.clicked.connect(_safe_slot(submit))
    website.clicked.connect(_safe_slot(open_page))
    timer.timeout.connect(_safe_slot(poll))
    editor.textChanged.connect(_safe_slot(count_text))
    count_text()
    return index, activate


def _show_beginner_tutorial(panel, initial_tab=0):
    q = _qt()
    W, Qt = q['QtWidgets'], q['Qt']
    dialog = W.QDialog(panel)
    dialog.setObjectName('extBeginnerGuideDialog')
    dialog.setStyleSheet(_BEGINNER_GUIDE_QSS)
    dialog.setMinimumSize(560, 420)
    dialog.resize(760, 580)

    def label(name, text):
        item = W.QLabel()
        item.setObjectName(name)
        item.setTextFormat(Qt.PlainText)
        item.setTextInteractionFlags(Qt.TextSelectableByMouse)
        item.setWordWrap(True)
        item.setText(text)
        return item

    root = W.QVBoxLayout(dialog)
    root.setContentsMargins(18, 17, 18, 14)
    root.setSpacing(12)
    header = W.QHBoxLayout()
    page_title = label('compareTitle', '')
    header.addWidget(page_title, 1)
    header.addWidget(label('guideHint', '拖选文字，按 Ctrl + C 复制'))
    root.addLayout(header)
    tabs = W.QTabWidget()
    tabs.setObjectName('extBeginnerGuideTabs')
    tabs.setUsesScrollButtons(True)
    tabs.setElideMode(Qt.ElideNone)
    root.addWidget(tabs, 1)
    for title, intro, steps in _BEGINNER_TUTORIAL_TABS:
        page = W.QScrollArea()
        page.setWidgetResizable(True)
        page.setFrameShape(W.QFrame.NoFrame)
        page.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page.viewport().setObjectName('guideViewport')
        body = W.QWidget()
        body.setObjectName('guideBody')
        column = W.QVBoxLayout(body)
        column.setContentsMargins(0, 10, 8, 4)
        column.setSpacing(10)
        column.addWidget(label('guideIntro', intro))
        for number, heading, text in steps:
            card = W.QFrame()
            card.setObjectName('guideCard')
            grid = W.QGridLayout(card)
            grid.setContentsMargins(12, 12, 15, 13)
            grid.setHorizontalSpacing(12)
            grid.setVerticalSpacing(6)
            badge = label('guideNumber', number)
            badge.setAlignment(Qt.AlignCenter)
            badge.setFixedSize(44, 28)
            grid.addWidget(badge, 0, 0, Qt.AlignTop)
            grid.addWidget(label('guideHeading', heading), 0, 1)
            grid.addWidget(label('guideText', text), 1, 1)
            grid.setColumnStretch(1, 1)
            column.addWidget(card)
        column.addStretch(1)
        page.setWidget(body)
        tabs.addTab(page, title)

    feedback_index, activate_feedback = _add_feedback_tab(panel, dialog, tabs, label)
    footer = W.QHBoxLayout()
    copy_btn = W.QPushButton('复制本地歌词库路径')
    copy_btn.setObjectName('extGuideCopyPathBtn')
    copy_btn.setAutoDefault(False)
    hint = label('guideHint', '')
    feedback_btn = W.QPushButton('提交反馈')
    feedback_btn.setObjectName('beginnerGuideFeedbackBtn')
    feedback_btn.setAutoDefault(False)
    feedback_btn.setToolTip('在教程里写下问题或建议，确认后再发送')
    close_btn = W.QPushButton('关闭')
    close_btn.setAutoDefault(False)
    close_btn.setObjectName('compareSwitch')
    close_btn.clicked.connect(dialog.accept)

    def copy_path():
        try:
            W.QApplication.clipboard().setText(splayer_lyric_staging_dir())
            hint.setText('已复制，按 Ctrl + V 粘贴')
        except Exception:
            hint.setText('复制失败，请手动复制上方路径')

    def open_feedback():
        if tabs.currentIndex() == feedback_index:
            activate_feedback()
        else:
            tabs.setCurrentIndex(feedback_index)

    def change_page(index):
        is_feedback = index == feedback_index
        dialog.setWindowTitle('提交反馈 · 自动附带设备信息与今日日志' if is_feedback else '新手教程 · 第一次使用巴士提词器')
        page_title.setText('提交反馈' if is_feedback else '新手教程')
        copy_btn.setVisible(index == 3)
        if is_feedback:
            activate_feedback()
        hint.clear()

    copy_btn.clicked.connect(_safe_slot(copy_path))
    feedback_btn.clicked.connect(_safe_slot(open_feedback))
    footer.addWidget(copy_btn)
    footer.addWidget(hint, 1)
    footer.addWidget(feedback_btn)
    footer.addWidget(close_btn)
    root.addLayout(footer)
    tabs.setCurrentIndex(max(0, min(_as_int(initial_tab, 0), tabs.count() - 1)))
    tabs.currentChanged.connect(_safe_slot(change_page))
    change_page(tabs.currentIndex())
    try:
        dialog.exec_()
    finally:
        dialog.deleteLater()


def _feedback_entry_button(panel, parent, name):
    q = _qt()
    button = q['QtWidgets'].QPushButton('💬 提交反馈', parent)
    button.setObjectName(name)
    button.setAutoDefault(False)
    button.setCursor(q['Qt'].PointingHandCursor)
    button.setToolTip('直接反馈问题或建议：自动识别设备信息并默认附带今日脱敏日志，无需打开浏览器')
    button.setStyleSheet(_feedback_button_qss('QPushButton#' + name))
    button.clicked.connect(_safe_slot(lambda: _show_beginner_tutorial(panel, initial_tab=len(_BEGINNER_TUTORIAL_TABS))))
    return button


def _beginner_guide_button(panel, parent, name):
    q = _qt()
    button = q['QtWidgets'].QPushButton('新手教程', parent)
    button.setObjectName(name)
    button.setCursor(q['Qt'].PointingHandCursor)
    button.setToolTip('普通模式 3 步上手、外观与同步微调、常见问题、超级模式插件安装与更新、提交反馈')
    button.setStyleSheet("""
        QPushButton { color: #fff5f3; background: #8a5361; border: 1px solid #b57d88;
                      border-radius: 7px; font-size: 12px; font-weight: bold; padding: 5px 9px; }
        QPushButton:hover { background: #a76979; border-color: #e1acb4; }
        QPushButton:pressed { background: #633b48; }
    """)
    button.clicked.connect(_safe_slot(lambda: _show_beginner_tutorial(panel)))
    return button


def _splayer_select_mode_player(panel, direct):
    combo = getattr(panel, 'player_combo', None)
    if combo is None:
        return
    index = combo.findText(SPLAYER_PLAYER_NAME if direct else '网易云音乐')
    if index >= 0 and combo.currentIndex() != index:
        combo.setCurrentIndex(index)


def _splayer_compare_modes(panel):
    q = _qt()
    W, Qt = q['QtWidgets'], q['Qt']
    dialog = W.QDialog(panel)
    dialog.setObjectName('extSyncModeCompareDialog')
    dialog.setWindowTitle('模式区别')
    dialog.setStyleSheet(_SYNC_COMPARE_QSS)
    dialog.setMinimumSize(500, 360)
    dialog.resize(700, 540)
    root = W.QVBoxLayout(dialog)
    root.setContentsMargins(22, 20, 22, 18)
    root.setSpacing(13)
    top = W.QHBoxLayout()
    title = W.QLabel('普通模式 vs ✦ 超级模式 详尽对比')
    title.setObjectName('compareTitle')
    title.setWordWrap(True)
    top.addWidget(title, 1)
    badge = W.QLabel()
    badge.setObjectName('compareState')
    top.addWidget(badge, 0, Qt.AlignVCenter)
    root.addLayout(top)

    # Keep the column titles in view while the seven sections scroll together.
    columns = W.QHBoxLayout()
    columns.setSpacing(10)
    columns.setContentsMargins(0, 0, 7, 0)
    for mode, caption in (('standard', '普通模式'), ('super', '✦ 超级模式')):
        heading = W.QLabel(caption)
        heading.setProperty('modeColumn', mode)
        columns.addWidget(heading, 1)
    root.addLayout(columns)
    scroll = W.QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(W.QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
    scroll.viewport().setObjectName('compareViewport')
    scroll.viewport().setAutoFillBackground(False)
    body = W.QWidget()
    body.setObjectName('compareBody')
    rows = W.QVBoxLayout(body)
    rows.setContentsMargins(0, 0, 0, 0)
    rows.setSpacing(9)
    rows.setSizeConstraint(W.QLayout.SetMinAndMaxSize)
    for number, (name, normal, direct) in enumerate(_SYNC_COMPARE_ROWS, 1):
        card = W.QFrame()
        card.setObjectName('compareRow')
        grid = W.QGridLayout(card)
        grid.setContentsMargins(14, 11, 14, 13)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(7)
        heading = W.QLabel('%02d    %s' % (number, name))
        heading.setObjectName('compareHeading')
        grid.addWidget(heading, 0, 0, 1, 2)
        for col, text in enumerate((normal, direct)):
            cell = W.QLabel(text)
            cell.setTextFormat(Qt.PlainText)
            cell.setWordWrap(True)
            cell.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            cell.setTextInteractionFlags(Qt.TextSelectableByMouse)
            if col:
                cell.setObjectName('compareDirect')
            grid.setColumnStretch(col, 1)
            grid.addWidget(cell, 1, col)
        rows.addWidget(card)
    rows.addStretch(1)
    scroll.setWidget(body)
    body.setAutoFillBackground(False)
    root.addWidget(scroll, 1)

    footer = W.QHBoxLayout()
    switch = W.QPushButton()
    switch.setObjectName('compareSwitch')
    switch.setAutoDefault(False)
    close = W.QPushButton('知道了')
    close.setDefault(True)
    close.clicked.connect(_safe_slot(lambda: dialog.accept()))
    footer.addWidget(switch)
    footer.addStretch(1)
    footer.addWidget(close)
    root.addLayout(footer)

    def reflect(strong):
        badge.setText('当前 · ✦ 超级模式' if strong else '当前 · 普通模式')
        switch.setText('切换回普通模式（网易云音乐）' if strong else '一键切至超级模式')
        switch.setProperty('targetSuper', not strong)

    def toggle():
        direct = bool(switch.property('targetSuper'))
        check = panel._ext_splayer_check
        if not direct:
            check.setChecked(False)
        _splayer_select_mode_player(panel, direct)
        if direct:
            check.setChecked(True)
        panel._ext_sync_mode_refresh()
        dialog.accept()

    switch.clicked.connect(_safe_slot(toggle))
    reflect(_splayer_is_super_mode(panel))
    panel._ext_sync_compare_refresh = reflect
    try:
        dialog.exec_()
    finally:
        panel._ext_sync_compare_refresh = None
        dialog.deleteLater()


def _splayer_build_mode_card(panel, anchor, check, label, review, upload, plugin):
    existing = getattr(panel, '_ext_sync_card_refresh', None)
    if callable(existing):
        return existing
    q = _qt()
    W, Qt = q['QtWidgets'], q['Qt']
    combo = getattr(panel, 'player_combo', None)
    source = getattr(panel, 'source_combo', None)
    player_layout = _layout_containing(combo) if combo is not None else None
    source_layout = _layout_containing(source) if source is not None else None
    priority = _MIXED.get('btn')
    source_widgets = [source, _MIXED.get('check'), priority]
    if source_layout is not None:
        for i in range(source_layout.count()):
            widget = source_layout.itemAt(i).widget()
            if isinstance(widget, W.QLabel) and widget.text().strip().rstrip('：:') == '歌词源':
                source_widgets.append(widget)
    if priority is not None:
        priority.setStyleSheet("""
            QPushButton { background: rgba(33,31,39,212); color: #e7e1de; border-radius: 7px;
                          padding: 4px 6px; border: 1px solid rgba(238,229,226,46); }
            QPushButton:hover { background: #43313b; border-color: #b57d88; }
        """)
    class SyncModeCard(W.QFrame):
        """Let the status sit beneath the heading on narrow host panels."""
        stacked = True

        def fit_header(self):
            if not self.isVisible():
                return
            required = (sum(w.sizeHint().width() for w in (badge, title, label, check))
                        + 4 * header.horizontalSpacing() + 26)
            stacked = self.width() < required
            if self.stacked != stacked:
                self.stacked = stacked
                header.removeWidget(label)
                if stacked:
                    header.addWidget(label, 1, 0, 1, 5, Qt.AlignLeft)
                else:
                    header.addWidget(label, 0, 2)

        def resizeEvent(self, event):
            super().resizeEvent(event)
            self.fit_header()

        def showEvent(self, event):
            super().showEvent(event)
            self.fit_header()

    card = SyncModeCard()
    card.setObjectName('extSyncModeCard')
    card.setStyleSheet(_SYNC_MODE_GLASS)
    body = W.QVBoxLayout(card)
    body.setSpacing(7)
    header = W.QGridLayout()
    header.setHorizontalSpacing(8)
    header.setVerticalSpacing(5)
    badge, title, subtitle = W.QLabel(card), W.QLabel(card), W.QLabel(card)
    badge.setObjectName('extSyncModeBadge')
    title.setObjectName('extSyncModeTitle')
    subtitle.setObjectName('extSyncModeSubtitle')
    subtitle.setTextFormat(Qt.PlainText)
    subtitle.setWordWrap(True)
    subtitle.setMinimumWidth(0)
    header.addWidget(badge, 0, 0)
    header.addWidget(title, 0, 1)
    header.addWidget(label, 1, 0, 1, 5, Qt.AlignLeft)
    header.setColumnStretch(3, 1)
    header.addWidget(check, 0, 4, Qt.AlignRight)
    body.addLayout(header)
    body.addWidget(subtitle)
    actions = W.QHBoxLayout()
    actions.setSpacing(7)
    for button in (review, upload, plugin):
        actions.addWidget(button)
    actions.addStretch(1)
    feedback_entry = _feedback_entry_button(panel, card, 'extSyncModeFeedbackBtn')
    actions.addWidget(feedback_entry)
    compare = W.QPushButton('模式区别', card)
    compare.setObjectName('extSyncModeCompareBtn')
    compare.setStyleSheet("""
        QPushButton#extSyncModeCompareBtn {
            color: #efc5cb; background: transparent; border: 1px solid rgba(181,125,136,85);
            padding: 5px 8px; border-radius: 7px;
        }
        QPushButton#extSyncModeCompareBtn:hover { background: rgba(181,125,136,44); border-color: #b57d88; }
    """)
    compare.setCursor(Qt.PointingHandCursor)
    compare.setToolTip('对比播放器、同步精度、歌词和 AI 功能，或一键切换模式')
    compare.clicked.connect(_safe_slot(lambda: _splayer_compare_modes(panel)))
    guide_btn = _beginner_guide_button(panel, card, 'extSyncModeGuideBtn')
    actions.addWidget(guide_btn)
    actions.addWidget(compare)
    body.addLayout(actions)
    if not _splayer_insert_mode_card(card, player_layout, source_layout, anchor):
        card.deleteLater()
        return None

    pill = W.QLabel(combo.parentWidget() if combo is not None else card)
    pill.setObjectName('extPlayerModePill')
    pill.setStyleSheet(_SYNC_MODE_PILL)
    if player_layout is None or not _insert_widgets_near(combo, [pill]):
        pill.hide()
    panel._ext_sync_mode_card = card
    panel._ext_sync_mode_feedback_btn = feedback_entry
    panel._ext_sync_mode_guide_btn = guide_btn
    panel._ext_player_mode_pill = pill

    def polish(widget):
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.updateGeometry()
        widget.update()

    def refresh(state):
        strong = _splayer_is_super_mode(panel, state)
        mode = 'super' if strong else 'standard'
        changed = card.property('syncMode') != mode
        if changed:
            for widget in source_widgets:
                if widget is not None:
                    widget.setVisible(not strong)
            upload.setVisible(strong)
            card.setProperty('syncMode', mode)
            compare_refresh = getattr(panel, '_ext_sync_compare_refresh', None)
            if callable(compare_refresh):
                compare_refresh(strong)
            pill.setProperty('syncMode', mode)
            badge.setText('✦ 超级模式' if strong else '普通模式')
            pill.setText(badge.text())
            title.setText('SPlayer-Next 直连引擎' if strong else '通用播放器同步')
            check.setText('直连' if strong else '启用 SPlayer 直连')
            review.setText('✦ AI 乐评 / 双语工作台' if strong else 'AI 乐评')
            body.setContentsMargins(13, 11 if strong else 8, 13, 11 if strong else 8)
            for widget in (card, badge, pill, review):
                polish(widget)
        if check.isChecked() != bool(state.get('enabled')):
            blocked = check.blockSignals(True)
            try:
                check.setChecked(bool(state.get('enabled')))
            finally:
                check.blockSignals(blocked)
        port = state.get('port') or 14558
        song = ' '.join(str(state.get('title') or '').split())
        kind = 'waiting'
        if not strong:
            status = '直连待机' if state.get('enabled') else '直连已关'
            detail = '当前使用下方「歌词源 / 混合词源」同步；切至 SPlayer-Next 或开启直连放歌自动进入超级模式'
        elif not state.get('online'):
            status = '○ 等待连接 · %s' % port
            detail = '等待 SPlayer-Next 外部 API（%s）· 歌词源已隐藏，无词时自动多源兜底' % port
        else:
            playing = state.get('state') == 'playing'
            kind = 'live' if playing else 'paused'
            lyric = '无词兜底' if state.get('lyric_empty') else '等待读词'
            if state.get('lyric_cached'):
                lyric = '逐字双语' if state.get('word_timed') and state.get('has_translation') else '歌词就绪'
            status = '● %s · %s' % ('播放中' if playing else '已暂停', lyric)
            detail = ('正在直连：《%s》' % song if song else '已连接 SPlayer-Next') + ' · 毫秒时钟与逐字/双语直通，歌词源已由超级模式接管'
        status_changed = label.text() != status
        if status_changed:
            label.setText(status)
        if subtitle.text() != detail:
            subtitle.setText(detail)
        if label.property('statusKind') != kind:
            label.setProperty('statusKind', kind)
            polish(label)
        if changed or status_changed:
            card.fit_header()

    panel._ext_sync_card_refresh = refresh
    return refresh


def _register_splayer_player_spec(module_globals):
    """Add SPlayer-Next to the host ``DEFAULT_PLAYERS`` mapping (never overwrite)."""
    _splayer_filter_player_options(module_globals)
    added = False
    try:
        players = (module_globals or {}).get('DEFAULT_PLAYERS')
        if isinstance(players, dict) and SPLAYER_PLAYER_NAME not in players:
            players[SPLAYER_PLAYER_NAME] = dict(SPLAYER_PLAYER_SPEC)
            added = True
            log('SPlayer-Next已注册为提词器播放器选项',
                detail='scope=DEFAULT_PLAYERS | process=%s'
                       % SPLAYER_PLAYER_SPEC.get('process'))
    except Exception as exc:
        log('SPlayer-Next注册播放器选项失败', exc=exc)
    # ``ControlPanel.refresh_player_list`` rebuilds the combo from
    # ``PLAYER_BUILTIN_ORDER`` (only names already present in ``players``), so
    # without this the new entry would disappear on the next refresh.
    try:
        order = (module_globals or {}).get('PLAYER_BUILTIN_ORDER')
        if isinstance(order, (list, tuple)) and SPLAYER_PLAYER_NAME not in order:
            updated = list(order) + [SPLAYER_PLAYER_NAME]
            module_globals['PLAYER_BUILTIN_ORDER'] = (
                tuple(updated) if isinstance(order, tuple) else updated)
            added = True
            log('SPlayer-Next已加入内置播放器顺序',
                detail='scope=PLAYER_BUILTIN_ORDER | order=%s' % ', '.join(updated))
    except Exception as exc:
        log('SPlayer-Next注册播放器顺序失败', exc=exc)
    return added


def _splayer_auto_start_bridge(panel=None):
    """Enable + start the direct bridge when SPlayer-Next is chosen in the combo."""
    _splayer_trigger_ai_plugin_autoinstall(reason='auto-start')
    try:
        enabled = bool(splayer_direct_cfg(peek=True).get('enabled'))
    except Exception:
        enabled = False
    if not enabled:
        try:
            save_ext_settings({'splayer_direct': {'enabled': True}})
        except Exception as exc:
            log('SPlayer直连自动开启设置保存失败', exc=exc)
        try:
            with _SPLAYER['lock']:
                _SPLAYER['enabled'] = True
                _SPLAYER['cfg_at'] = time.monotonic()
        except Exception:
            pass
    try:
        bridge = _splayer_bridge(auto_start=False)
        started = bool(bridge is not None and bridge.ensure_started())
    except Exception as exc:
        log('SPlayer直连自动启动失败', exc=exc)
        started = False
    check = getattr(panel, '_ext_splayer_check', None) if panel is not None else None
    if check is not None:
        try:
            check.blockSignals(True)
            check.setChecked(True)
        except Exception:
            pass
        try:
            check.blockSignals(False)
        except Exception:
            pass
    return started


def _on_splayer_player_selected(panel, name):
    """React to ``player_combo`` changes without disturbing the seamless fallback."""
    token = str(name or '').strip()
    if token != SPLAYER_PLAYER_NAME:
        # 网易云/QQ/酷狗: the existing MediaSessionSync arbitration already lets a
        # playing other player win over a paused SPlayer snapshot.  The bridge is
        # intentionally left running so switching back is instant.
        try:
            with _SPLAYER['lock']:
                takeover = bool(_SPLAYER.get('takeover_active'))
        except Exception:
            takeover = False
        if token and takeover:
            log('播放器已切换，SPlayer直连转入无缝回退', detail='player=%s' % token)
        return
    _splayer_trigger_ai_plugin_autoinstall(reason='player-selected')
    started = _splayer_auto_start_bridge(panel)
    try:
        panel.status.setText('状态：已选择 SPlayer-Next，直连%s'
                             % ('已就绪' if started else '正在启动'))
    except Exception:
        pass
    log('提词器播放器已切换为SPlayer-Next', detail=(
        'bridge=%d | process=%s | fallback=other-player-keeps-clock'
        % (1 if started else 0, SPLAYER_PLAYER_SPEC.get('process'))))


def _install_splayer_player_option(panel):
    """Inject SPlayer-Next into ``panel.players`` / ``player_combo`` once."""
    _splayer_prune_players(getattr(panel, 'players', None))
    ok = False
    try:
        players = getattr(panel, 'players', None)
        if isinstance(players, dict) and SPLAYER_PLAYER_NAME not in players:
            players[SPLAYER_PLAYER_NAME] = dict(SPLAYER_PLAYER_SPEC)
            ok = True
    except Exception as exc:
        log('SPlayer-Next播放器字典注入失败', exc=exc)
    combo = getattr(panel, 'player_combo', None)
    if combo is None:
        return ok
    try:
        finder = getattr(combo, 'findText', None)
        if callable(finder) and finder(SPLAYER_PLAYER_NAME) < 0:
            combo.addItem(SPLAYER_PLAYER_NAME)
            ok = True
            log('SPlayer-Next播放器选项已注入', detail='scope=player_combo')
    except Exception as exc:
        log('SPlayer-Next播放器选项注入失败', exc=exc)
    _splayer_restore_player(panel, legacy=_splayer_legacy_selection(panel, _G))
    if not getattr(panel, '_ext_splayer_player_bound', False):
        try:
            signal = getattr(combo, 'currentTextChanged', None)
            connect = getattr(signal, 'connect', None)

            def _on_selected(text):
                _on_splayer_player_selected(panel, text)

            if callable(connect):
                connect(_safe_slot(_on_selected))
                panel._ext_splayer_player_bound = True
        except Exception as exc:
            log('SPlayer-Next播放器选择监听失败', exc=exc)
    return ok


# --------------------------------------------------------------------------------------
# Built-in SPlayer-Next bridge plugin (1.2.0)
# Keep the exported source identical to splayer_plugin/limbus-lyric-bridge.js.
# --------------------------------------------------------------------------------------
_SPLAYER_BUILTIN_PLUGIN_FILENAME = 'limbus-lyric-bridge.js'
_SPLAYER_BUILTIN_PLUGIN_SOURCE = r'''/**
 * @name LimbusLyric 巴士提词器直连
 * @id limbus.lyric.bridge
 * @version 1.2.0
 * @description 与 LimbusLyric 巴士提词器联动：实时显示连接状态，并在切歌/换词时零延迟唤醒提词器同步逐字与双语歌词；歌词就绪时直接推送到提词器，导入歌曲选词后也能自动上屏。
 * @author LimbusLyric
 * @apiLevel 2
 * @grant network ui
 */

"use strict";

const PLUGIN_LABEL = "LimbusLyric 巴士提词器直连";
const DEFAULT_PORT = 14568;
const DEFAULT_POLL_INTERVAL_SEC = 5;
const MIN_PORT = 1024;
const MAX_PORT = 65535;
const MIN_POLL_INTERVAL_SEC = 2;
const MAX_POLL_INTERVAL_SEC = 60;
const STATUS_TIMEOUT_MS = 1500;
const NOTIFY_TIMEOUT_MS = 1000;
const PUSH_TIMEOUT_MS = 2500;
const TRACK_READY_RETRY_MS = [140, 350, 700];
const BRIDGE_PROTOCOL = "limbus-splayer-v2";
// This ID correlates requests from one plugin instance. The server issues the token.
const CLIENT_ID = Array.from({ length: 32 }, () =>
  Math.floor(Math.random() * 16).toString(16),
).join("");

const state = {
  port: DEFAULT_PORT,
  pollIntervalSec: DEFAULT_POLL_INTERVAL_SEC,
  notifyOnChange: true,
  connected: false,
  lastInfo: null,
  timer: null,
  checking: false,
  pendingCheck: false,
  endpointGeneration: 0,
  pairing: null,
  sequence: 0,
  trackGeneration: 0,
  track: null,
  pendingTrack: null,
  trackSending: null,
  pendingLyric: null,
  flushing: false,
  flushAgain: false,
};

// --------------------------------------------------------------------------------------
// helpers
// --------------------------------------------------------------------------------------
function log(level, ...args) {
  try {
    const logger = splayer.log;
    if (logger && typeof logger[level] === "function") {
      logger[level](...args);
    }
  } catch (err) {
    // Logging must never break the bridge.
  }
}

function logInfo(...args) {
  log("info", ...args);
}

function logWarn(...args) {
  log("warn", ...args);
}

function notifyUser(message) {
  try {
    if (typeof splayer.notify !== "function") return;
    const result = splayer.notify(message);
    if (result && typeof result.catch === "function") {
      result.catch(() => {});
    }
  } catch (err) {
    // Notifications are optional (older hosts may not expose them).
  }
}

function toNumber(value, fallback) {
  const number = typeof value === "number" ? value : Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function normalizePort(value) {
  const port = toNumber(value, DEFAULT_PORT);
  return Number.isInteger(port) && port >= MIN_PORT && port <= MAX_PORT ? port : DEFAULT_PORT;
}

function normalizeInterval(value) {
  const seconds = Math.round(toNumber(value, DEFAULT_POLL_INTERVAL_SEC));
  return Math.min(MAX_POLL_INTERVAL_SEC, Math.max(MIN_POLL_INTERVAL_SEC, seconds));
}

function normalizeSwitch(value) {
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return value !== 0;
  const text = String(value == null ? "" : value).trim().toLowerCase();
  if (["1", "true", "on", "yes", "enabled"].includes(text)) return true;
  if (["0", "false", "off", "no", "disabled", ""].includes(text)) return false;
  return true;
}

function readSetting(key, fallback) {
  try {
    if (typeof splayer.getSetting === "function") {
      const value = splayer.getSetting(key);
      if (value !== undefined && value !== null) return value;
    }
  } catch (err) {
    // Fall through to the declared default.
  }
  return fallback;
}

function parseBody(body) {
  if (body == null) return null;
  if (typeof body === "string") {
    try {
      return JSON.parse(body);
    } catch (err) {
      return null;
    }
  }
  return body;
}

function isBridgeResponse(data) {
  return data && data.ok === true && data.app === "LimbusLyric" &&
    data.protocol === BRIDGE_PROTOCOL && data.client === CLIENT_ID;
}

function endpointIsCurrent(endpoint) {
  return endpoint.port === state.port && endpoint.generation === state.endpointGeneration;
}

function pairingIsCurrent(pairing) {
  return pairing && pairing === state.pairing && endpointIsCurrent(pairing);
}

async function bridgeRequest(endpoint, path, options = {}) {
  const { token, payload, timeout = STATUS_TIMEOUT_MS } = options;
  const headers = {
    "X-Limbus-Bridge": BRIDGE_PROTOCOL,
    "X-Limbus-Client": CLIENT_ID,
  };
  if (token) headers["X-Limbus-Token"] = token;
  if (payload) headers["Content-Type"] = "application/json";
  const response = await splayer.request(
    `http://127.0.0.1:${endpoint.port}${path}`,
    {
      method: payload ? "POST" : "GET",
      headers,
      ...(payload ? { body: JSON.stringify(payload) } : {}),
      responseType: "json",
      timeout,
    },
  );
  return { status: response && response.status, body: parseBody(response && response.body) };
}

async function requestStatus(endpoint) {
  let pairing = state.pairing;
  if (pairingIsCurrent(pairing)) {
    const response = await bridgeRequest(endpoint, "/status", { token: pairing.token });
    if (pairingIsCurrent(pairing)) {
      if (response.status === 200 && isBridgeResponse(response.body)) {
        return { info: response.body, pairing };
      }
      if (response.status !== 401) return null;
      state.pairing = null;
    }
  }
  if (!endpointIsCurrent(endpoint)) return null;
  const pair = await bridgeRequest(endpoint, "/pair");
  if (!endpointIsCurrent(endpoint) || pair.status !== 200 ||
      !isBridgeResponse(pair.body) || typeof pair.body.token !== "string" ||
      !/^[A-Za-z0-9_-]{43}$/.test(pair.body.token)) {
    return null;
  }
  pairing = { ...endpoint, token: pair.body.token };
  const response = await bridgeRequest(endpoint, "/status", { token: pairing.token });
  return endpointIsCurrent(endpoint) && response.status === 200 && isBridgeResponse(response.body)
    ? { info: response.body, pairing }
    : null;
}

function describeSong(info) {
  const title = String(info.title || "").trim();
  const artist = String(info.artist || "").trim();
  if (!title) return "暂无同步歌曲";
  return artist ? `《${title}》 - ${artist}` : `《${title}》`;
}

function handleConnected(info) {
  const first = !state.connected;
  state.connected = true;
  state.lastInfo = info;
  if (!first) return;

  const version = String(info.ext_version || "未知版本");
  const wordState = info.word_timed ? "逐字歌词就绪" : "逐行歌词";
  const cacheState = info.lyric_cached
    ? "歌词缓存就绪（双语随音源）"
    : "歌词未缓存";
  logInfo(
    `已连接 LimbusLyric ${version}（端口 ${state.port}）；` +
      `当前歌曲：${describeSong(info)}；${wordState}；${cacheState}`,
  );

  if (state.notifyOnChange) {
    const ready = info.word_timed ? "逐字歌词直连就绪" : "歌词直连就绪";
    notifyUser(`已连接 LimbusLyric ${version}（${ready}）`);
  }
}

function handleDisconnected(reason) {
  if (!state.connected) return;
  state.connected = false;
  state.lastInfo = null;
  const suffix = reason ? `，${reason}` : "";
  logWarn(
    `LimbusLyric 提词器已断开（端口 ${state.port}${suffix}），` +
      `将在提词器恢复后自动重连`,
  );
  if (state.notifyOnChange) {
    notifyUser("LimbusLyric 提词器已断开");
  }
}

async function checkStatus() {
  if (state.checking) {
    // A port/interval change may arrive while a request is in flight; coalesce
    // that into one immediate follow-up instead of overlapping requests.
    state.pendingCheck = true;
    return;
  }
  state.checking = true;
  const endpoint = { port: state.port, generation: state.endpointGeneration };
  try {
    let result = null;
    try {
      result = await requestStatus(endpoint);
    } catch (err) {
      // A disconnected listener is retried on the next status poll.
    }
    if (!endpointIsCurrent(endpoint)) return;
    if (result) {
      state.pairing = result.pairing;
      handleConnected(result.info);
      void flushPending();
    } else {
      state.pairing = null;
      handleDisconnected("桥接身份校验失败或服务未启动");
    }
  } finally {
    state.checking = false;
    if (state.pendingCheck) {
      state.pendingCheck = false;
      setTimeout(() => {
        void checkStatus();
      }, 0);
    }
  }
}

function schedulePolling() {
  if (state.timer !== null) {
    clearInterval(state.timer);
    state.timer = null;
  }
  state.timer = setInterval(() => {
    void checkStatus();
  }, state.pollIntervalSec * 1000);
}

// --------------------------------------------------------------------------------------
// Ordered playback notifications and lyric delivery
// --------------------------------------------------------------------------------------
function trackKey(track) {
  if (!track || typeof track !== "object") return "";
  const id = String(track.id || "").trim();
  if (id) return "id:" + id;
  for (const key of ["path", "filePath", "file_path", "localPath"]) {
    if (typeof track[key] === "string" && track[key].trim()) {
      return "path:" + track[key].trim().split(String.fromCharCode(92)).join("/");
    }
  }
  return "";
}

function snapshot(value) {
  return JSON.parse(JSON.stringify(value));
}

async function readNowPlaying() {
  try {
    if (splayer.player && typeof splayer.player.getNowPlaying === "function") {
      return await splayer.player.getNowPlaying();
    }
  } catch (err) {
    // API level 2 can still bind lyrics using its trackChange snapshots.
  }
  return null;
}

async function postEvent(pairing, payload, push = false) {
  if (!pairingIsCurrent(pairing) || !state.connected) return "retry";
  try {
    const response = await bridgeRequest(pairing, push ? "/push-lyrics" : "/notify", {
      token: pairing.token,
      payload,
      timeout: push ? PUSH_TIMEOUT_MS : NOTIFY_TIMEOUT_MS,
    });
    if (!pairingIsCurrent(pairing)) return "retry";
    if (response.status === 401 || response.status === 404 || response.status === 503) {
      state.pairing = null;
      handleDisconnected("桥接会话已失效");
      return "retry";
    }
    if (response.status >= 200 && response.status < 300 &&
        response.body && response.body.ok === true && response.body.sequence === payload.sequence) {
      return "accepted";
    }
    if (response.status === 409 && response.body) {
      if (response.body.error === "stale-event") return "stale";
      if (response.body.error === "track-not-current") return "track-pending";
    }
  } catch (err) {
    // Keep the current request pending for the next successful status check.
  }
  return "retry";
}

function sendTrackNotice(pairing, notice) {
  if (!pairingIsCurrent(pairing)) return Promise.resolve("retry");
  const current = state.trackSending;
  if (current && current.notice === notice && current.pairing === pairing) {
    return current.promise;
  }
  const sending = { notice, pairing, promise: null };
  state.trackSending = sending;
  sending.promise = postEvent(pairing, notice).then((result) => {
    if (state.trackSending === sending) state.trackSending = null;
    if (pairingIsCurrent(pairing) && state.pendingTrack === notice && result !== "retry") {
      state.pendingTrack = null;
    }
    return result;
  });
  return sending.promise;
}

async function flushPending() {
  if (state.flushing) {
    state.flushAgain = true;
    return;
  }
  const pairing = state.pairing;
  if (!state.connected || !pairingIsCurrent(pairing)) return;
  state.flushing = true;
  try {
    const notice = state.pendingTrack;
    if (notice) {
      const result = await sendTrackNotice(pairing, notice);
      if (!pairingIsCurrent(pairing) || result === "retry") return;
      if (state.pendingTrack) return;
    }
    const item = state.pendingLyric;
    if (!item) return;
    const stillCurrent = () => item === state.pendingLyric && pairingIsCurrent(pairing) &&
      item.generation === state.trackGeneration && item.payload.trackKey === trackKey(state.track);
    if (!stillCurrent()) return;
    const payload = { ...item.payload };
    const push = Boolean(payload.lines && payload.lines.length && payload.trackKey);
    if (push) {
      const playing = await readNowPlaying();
      if (!stillCurrent()) return;
      if (playing && trackKey(playing.track) !== payload.trackKey) {
        state.pendingLyric = null;
        return;
      }
      if (playing && Number.isFinite(playing.lyricOffsetMs)) {
        payload.lyricOffsetMs = playing.lyricOffsetMs;
      }
    } else {
      delete payload.track;
      delete payload.lines;
    }
    const result = await postEvent(pairing, payload, push);
    if (!stillCurrent()) return;
    if (result === "accepted" || result === "stale") {
      state.pendingLyric = null;
    } else if (result === "track-pending" && !item.retryScheduled) {
      const retry = item.readyRetries || 0;
      if (retry < TRACK_READY_RETRY_MS.length) {
        item.readyRetries = retry + 1;
        item.retryScheduled = true;
        setTimeout(() => {
          item.retryScheduled = false;
          if (stillCurrent()) void flushPending();
        }, TRACK_READY_RETRY_MS[retry]);
      }
    }
  } finally {
    state.flushing = false;
    if (state.flushAgain) {
      state.flushAgain = false;
      setTimeout(() => void flushPending(), 0);
    }
  }
}

function handlePlayerEvent(event, payload) {
  const sequence = ++state.sequence;
  if (event === "trackChange") {
    state.track = payload && payload.track ? snapshot(payload.track) : null;
    state.trackGeneration += 1;
    const current = state.pendingLyric;
    if (current && current.payload.trackKey !== trackKey(state.track)) {
      state.pendingLyric = null;
    } else if (current) {
      // A replay of the same track snapshot must not invalidate its queued lyric.
      state.pendingLyric = {
        generation: state.trackGeneration,
        payload: { ...current.payload, sequence: ++state.sequence },
      };
    }
    state.pendingTrack = { event, sequence, trackKey: trackKey(state.track) };
    // Send the new track fence even while a previous track's lyric is in flight.
    void sendTrackNotice(state.pairing, state.pendingTrack);
    void flushPending();
    return;
  }
  const key = trackKey(state.track);
  if (event === "lyricChange") {
    const rows = payload && Array.isArray(payload.lines) ? payload.lines : [];
    const eventKey = trackKey(payload && payload.track) ||
      (payload && payload.trackId ? "id:" + String(payload.trackId).trim() : "");
    if (eventKey && eventKey !== key) return;
    state.pendingLyric = {
      generation: state.trackGeneration,
      payload: {
        event,
        sequence,
        trackKey: key,
        track: state.track,
        lines: key && rows.length ? snapshot(rows) : null,
      },
    };
    void flushPending();
    return;
  }
  void postEvent(state.pairing, { event, sequence, trackKey: key });
}

function bindPlayerEvents() {
  try {
    if (!splayer.player || typeof splayer.player.on !== "function") return;
    ["trackChange", "lyricChange", "playStateChange"].forEach((event) => {
      splayer.player.on(event, (payload) => {
        handlePlayerEvent(event, payload);
      });
    });
  } catch (err) {
    logWarn(`播放事件监听失败：${String(err && err.message ? err.message : err)}`);
  }
}

// --------------------------------------------------------------------------------------
// settings
// --------------------------------------------------------------------------------------
function applyPort(value) {
  const next = normalizePort(value);
  if (next === state.port) return;
  const previous = state.port;
  state.port = next;
  state.endpointGeneration += 1;
  state.pairing = null;
  // Do not report a disconnect for an intentional endpoint change; the next
  // probe will log the real state of the new port.
  state.connected = false;
  state.lastInfo = null;
  logInfo(`提词器状态端口已切换：${previous} -> ${next}`);
  void checkStatus();
}

function applyPollInterval(value) {
  const next = normalizeInterval(value);
  if (next === state.pollIntervalSec) return;
  state.pollIntervalSec = next;
  logInfo(`状态检测间隔已更新为 ${next} 秒`);
  schedulePolling();
}

function applyNotifyOnChange(value) {
  state.notifyOnChange = normalizeSwitch(value);
}

function bindSettingEvents() {
  const bind = (key, handler) => {
    try {
      if (typeof splayer.onSettingChange === "function") {
        splayer.onSettingChange(key, handler);
      }
    } catch (err) {
      logWarn(`设置监听注册失败：${key}`);
    }
  };
  bind("limbusPort", (value) => applyPort(value));
  bind("pollIntervalSec", (value) => applyPollInterval(value));
  bind("notifyOnChange", (value) => applyNotifyOnChange(value));
}

// --------------------------------------------------------------------------------------
// bootstrap
// --------------------------------------------------------------------------------------
splayer.register({
  events: ["trackChange", "lyricChange", "playStateChange"],
  settings: [
    {
      key: "limbusPort",
      type: "number",
      label: "提词器状态端口",
      default: DEFAULT_PORT,
      min: MIN_PORT,
      max: MAX_PORT,
    },
    {
      key: "pollIntervalSec",
      type: "number",
      label: "状态检测间隔（秒）",
      default: DEFAULT_POLL_INTERVAL_SEC,
      min: MIN_POLL_INTERVAL_SEC,
      max: MAX_POLL_INTERVAL_SEC,
    },
    {
      key: "notifyOnChange",
      type: "switch",
      label: "连接状态变化时弹窗提醒",
      default: true,
    },
  ],
});

state.port = normalizePort(readSetting("limbusPort", DEFAULT_PORT));
state.pollIntervalSec = normalizeInterval(
  readSetting("pollIntervalSec", DEFAULT_POLL_INTERVAL_SEC),
);
state.notifyOnChange = normalizeSwitch(readSetting("notifyOnChange", true));

bindSettingEvents();
bindPlayerEvents();
logInfo(
  `${PLUGIN_LABEL} 已启动：端口 ${state.port}，每 ${state.pollIntervalSec} 秒检测一次`,
);
void checkStatus();
schedulePolling();
'''
_SPLAYER_BUILTIN_PLUGIN_B64 = base64.b64encode(
    _SPLAYER_BUILTIN_PLUGIN_SOURCE.encode('utf-8')).decode('ascii')


# BEGIN LimbusLyric SPlayer AI plugin integration
_SPLAYER_AI_PLUGIN_ID = 'limbus.ai.assistant'
_SPLAYER_AI_PLUGIN_FILENAME = 'limbus-ai-assistant.js'
_SPLAYER_AI_PLUGIN_B64 = (
    'LyoqCiAqIEBuYW1lIExpbWJ1c0x5cmljIEFJIOmfs+S5kOWKqeaJiwogKiBAaWQgbGltYnVzLmFpLmFzc2lzdGFudAogKiBA'
    'dmVyc2lvbiAxLjUuMQogKiBAZGVzY3JpcHRpb24g5o6l5YWl6Ieq5a6a5LmJIEFJIOaooeWei++8iE9wZW5BSSDlhbzlrrkg'
    'LyBBbnRocm9waWMgLyDmnKzlnLAgT2xsYW1h77yJ77yM5pSv5oyB6ZW/56+H5LmQ6K+E5LiO5qGM6Z2i5Y6G5Y+y44CB55u4'
    '5Ly85q2M5puy5o6o6I2Q44CB6Ieq5Yqo55S15Y+w44CB5Y+M6K+t5q2M6K+N57+76K+R5LiO5o+Q6K+N5Zmo5ZCM5q2l44CB'
    '5rCb5Zu06L+H5ruk44CCCiAqIEBhdXRob3IgTGltYnVzTHlyaWMKICogQGFwaUxldmVsIDUKICogQGdyYW50IG5ldHdvcmsg'
    'Y29udHJvbCB1aSBsaWJyYXJ5CiAqLwoidXNlIHN0cmljdCI7Cgpjb25zdCBPTkxJTkVfUExBVEZPUk1TID0gWyJuZXRlYXNl'
    'IiwgInFxbXVzaWMiLCAia3Vnb3UiXTsKY29uc3QgTFlSSUNfU09VUkNFID0gImFpX2x5cmljIjsKY29uc3QgQlJJREdFX1BS'
    'T1RPQ09MID0gImxpbWJ1cy1zcGxheWVyLXYyIjsKY29uc3QgQ09ORklHX1RPQVNUID0gIuivt+WFiOWcqOOAjOaPkuS7tueu'
    'oeeQhiDihpIgTGltYnVzTHlyaWMgQUkg6Z+z5LmQ5Yqp5omLIOKGkiDorr7nva7jgI3kuK3loavlhpnmqKHlnovphY3nva4i'
    'Owpjb25zdCBNRU5VX1BFTkRJTkdfVE9BU1QgPSAi5q2j5Zyo6K+35rGCIEFJ77yM5a6M5oiQ5ZCO5bCG6YCa6L+H57O757uf'
    '6YCa55+l6L+U5Zue4oCmIjsKY29uc3QgTUFYX01PREVMX1RFWFQgPSAxMDQ4NTc2OwoKY29uc3Qgc2V0dGluZ3MgPSBbCiAg'
    'ewogICAga2V5OiAicHJvdG9jb2wiLCB0eXBlOiAic2VsZWN0IiwgbGFiZWw6ICLmqKHlnovljY/orq4iLCBkZWZhdWx0OiAi'
    'b3BlbmFpLWNvbXBhdGlibGUiLAogICAgZGVzY3JpcHRpb246ICLpgInmi6nmqKHlnovmnI3liqHkvb/nlKjnmoQgQVBJIOWN'
    'j+iuruOAgiIsCiAgICBvcHRpb25zOiBbCiAgICAgIHsgbGFiZWw6ICJPcGVuQUkg5YW85a65IiwgdmFsdWU6ICJvcGVuYWkt'
    'Y29tcGF0aWJsZSIgfSwKICAgICAgeyBsYWJlbDogIkFudGhyb3BpYyIsIHZhbHVlOiAiYW50aHJvcGljIiB9LAogICAgXSwK'
    'ICB9LAogIHsKICAgIGtleTogImJhc2VVcmwiLCB0eXBlOiAidGV4dCIsIGxhYmVsOiAiQVBJIOWcsOWdgCIsIGRlZmF1bHQ6'
    'ICJodHRwczovL2FwaS5vcGVuYWkuY29tL3YxIiwKICAgIHBsYWNlaG9sZGVyOiAiaHR0cHM6Ly9hcGkub3BlbmFpLmNvbS92'
    'MSDmiJYgaHR0cDovLzEyNy4wLjAuMToxMTQzNC92MSIsCiAgICBkZXNjcmlwdGlvbjogIuWhq+WGmeacjeWKoeWcsOWdgO+8'
    'jOmdnuacrOacuuWcsOWdgOmhu+S9v+eUqCBIVFRQU+OAgiIsCiAgfSwKICB7CiAgICBrZXk6ICJhcGlLZXkiLCB0eXBlOiAi'
    'dGV4dCIsIGxhYmVsOiAiQVBJIEtleSIsIGRlZmF1bHQ6ICIiLAogICAgcGxhY2Vob2xkZXI6ICLloavlhaUgQVBJIEtlee+8'
    'iOacrOWcsCBPbGxhbWEg5Y+v55WZ56m677yJIiwKICAgIGRlc2NyaXB0aW9uOiAi5aGr5YaZ5pyN5Yqh5o+Q5L6b55qE5a+G'
    '6ZKl77yM5pys5py6IE9wZW5BSSDlhbzlrrnmnI3liqHlj6/nlZnnqbrjgIIiLAogIH0sCiAgewogICAga2V5OiAibW9kZWwi'
    'LCB0eXBlOiAidGV4dCIsIGxhYmVsOiAi5qih5Z6LIiwgZGVmYXVsdDogIiIsCiAgICBwbGFjZWhvbGRlcjogIuWmgiBncHQt'
    'NG8tbWluaSAvIGRlZXBzZWVrLWNoYXQgLyBjbGF1ZGUtc29ubmV0LTQtNSIsCiAgICBkZXNjcmlwdGlvbjogIuWhq+WGmeao'
    'oeWei+acjeWKoeS4reeahOaooeWeiyBJROOAgiIsCiAgfSwKICB7CiAgICBrZXk6ICJ0ZXN0Q29ubmVjdGlvblRyaWdnZXIi'
    'LCB0eXBlOiAic3dpdGNoIiwgZGVmYXVsdDogZmFsc2UsCiAgICBsYWJlbDogIuS4gOmUrua1i+ivlSBBSSDov57pgJrmgKfv'
    'vIjliIfmjaLljbPmtYvvvIkiLAogICAgZGVzY3JpcHRpb246ICLmi6jliqjmraTlvIDlhbPnq4vljbPmtYvor5XlvZPliY0g'
    'QUkg5qih5Z6L5piv5ZCm6L+e6YCa5bm25by55Ye65bu26L+f5LiO54q25oCB77yb5Lmf5Y+v5Zyo5q2M5puy5YiX6KGo5Y+z'
    '6ZSu6I+c5Y2V5rWL6K+VIiwKICB9LAogIHsKICAgIGtleTogIm1heE91dHB1dFRva2VucyIsIHR5cGU6ICJudW1iZXIiLCBk'
    'ZWZhdWx0OiAwLCBtaW46IDAsIG1heDogMTA0ODU3NiwKICAgIGxhYmVsOiAi5pyA5aSn6L6T5Ye6IFRva2VuIOS4iumZkO+8'
    'iDAgPSDkuI3pmZDliLbvvIkiLAogICAgZGVzY3JpcHRpb246ICLpu5jorqQgMO+8mk9wZW5BSSDlhbzlrrnmjqXlj6PkuI3k'
    'vKDkuIrpmZDvvIznlLHmqKHlnovoh6rliqjkvb/nlKjlrozmlbTovpPlh7rpooTnrpfvvIjpgILphY0gMU0g5LiK5LiL5paH'
    '5LiO5oCd6ICD5qih5Z6L77yJ77ybQW50aHJvcGljIOWNj+iuruS4uiAwIOaXtum7mOiupCA4MTky77yb5Lmf5Y+v5omL5Yqo'
    '5aGr5YWl5pyA6auYIDEwNDg1NzYiLAogIH0sCiAgewogICAga2V5OiAicmVxdWVzdFRpbWVvdXRTZWMiLCB0eXBlOiAibnVt'
    'YmVyIiwgbGFiZWw6ICJBSSDnrYnlvoXotoXml7bvvIjnp5LvvIkiLCBkZWZhdWx0OiAxMjAsIG1pbjogMTUsIG1heDogNjAw'
    'LAogICAgZGVzY3JpcHRpb246ICLljZXmrKHnrYnlvoUgQUkg5Zue5aSN55qE5pyA6ZW/5pe26Ze077yIMTXigJM2MDAg56eS'
    '77yM6buY6K6kIDEyMCDnp5LvvInjgILotoXov4cgNjAg56eS5pe26Ieq5Yqo6YCa6L+H5pys5py65o+Q6K+N5Zmo6ZW/6L+e'
    '5o6l562J5b6F77yM6YG/5YWN5oCd6ICD5qih5Z6L5Zue562U6L6D5oWi6KKr5oiq5pat44CCIiwKICB9LAogIHsKICAgIGtl'
    'eTogInNlYXJjaFBsYXRmb3JtIiwgdHlwZTogInNlbGVjdCIsIGxhYmVsOiAi5o6o6I2Q5pCc5q2M5bmz5Y+wIiwgZGVmYXVs'
    'dDogIm5ldGVhc2UiLAogICAgZGVzY3JpcHRpb246ICLkvJjlhYjlnKjpgInlrprlubPlj7DmkJzntKIgQUkg5o6o6I2Q5puy'
    '55uu44CCIiwKICAgIG9wdGlvbnM6IFsKICAgICAgeyBsYWJlbDogIue9keaYk+S6kSIsIHZhbHVlOiAibmV0ZWFzZSIgfSwK'
    'ICAgICAgeyBsYWJlbDogIlFRIOmfs+S5kCIsIHZhbHVlOiAicXFtdXNpYyIgfSwKICAgICAgeyBsYWJlbDogIumFt+eLlyIs'
    'IHZhbHVlOiAia3Vnb3UiIH0sCiAgICAgIHsgbGFiZWw6ICLku4XmnKzlnLDmm7LlupMiLCB2YWx1ZTogImxpYnJhcnkiIH0s'
    'CiAgICBdLAogIH0sCiAgewogICAga2V5OiAicmVjb21tZW5kQ291bnQiLCB0eXBlOiAibnVtYmVyIiwgbGFiZWw6ICLmr4/m'
    'rKHmjqjojZDpppbmlbAiLCBkZWZhdWx0OiA1LCBtaW46IDEsIG1heDogMTUsCiAgICBkZXNjcmlwdGlvbjogIuiuvue9ruWN'
    'leasoeacgOWkmuWKoOWFpemYn+WIl+eahOaOqOiNkOmmluaVsOOAgiIsCiAgfSwKICB7CiAgICBrZXk6ICJhdXRvUmFkaW9F'
    'bmFibGVkIiwgdHlwZTogInN3aXRjaCIsIGxhYmVsOiAiQUkg6Ieq5Yqo55S15Y+wIiwgZGVmYXVsdDogZmFsc2UsCiAgICBk'
    'ZXNjcmlwdGlvbjogIumYn+WIl+aOpei/keaSreWujOaXtu+8jOeUqOebuOS8vOabsuebrue7reaSreOAgiIsCiAgfSwKICB7'
    'CiAgICBrZXk6ICJhdXRvUmFkaW9UaHJlc2hvbGQiLCB0eXBlOiAibnVtYmVyIiwgbGFiZWw6ICLoh6rliqjnlLXlj7Dliank'
    'vZnmm7Lnm67pmIjlgLwiLCBkZWZhdWx0OiAyLCBtaW46IDEsIG1heDogMTAsCiAgICBkZXNjcmlwdGlvbjogIuWJqeS9meab'
    'suebruaVsOi+vuWIsOivpemYiOWAvOaXtuinpuWPkee7reaSreOAgiIsCiAgfSwKICB7CiAgICBrZXk6ICJhdXRvVHJhbnNs'
    'YXRlTHlyaWNzIiwgdHlwZTogInN3aXRjaCIsIGxhYmVsOiAi6Ieq5Yqo57+76K+R5q2M6K+NIiwgZGVmYXVsdDogZmFsc2Us'
    'CiAgICBkZXNjcmlwdGlvbjogIuatjOivjee8uuWwkeivkeaWh+aXtuiHquWKqOWwneivlee/u+ivkeOAgiIsCiAgfSwKICB7'
    'CiAgICBrZXk6ICJ0cmFuc2xhdGVUYXJnZXRMYW5nIiwgdHlwZTogInRleHQiLCBsYWJlbDogIuatjOivjee/u+ivkeebruag'
    'h+ivreiogCIsIGRlZmF1bHQ6ICLnroDkvZPkuK3mlociLAogICAgZGVzY3JpcHRpb246ICLloavlhpnluIzmnJvlnKjlj4zo'
    'r63mrYzor43kuK3mmL7npLrnmoTnv7vor5Hor63oqIDjgIIiLAogIH0sCiAgewogICAga2V5OiAic3luY1RyYW5zbGF0aW9u'
    'VG9MaW1idXMiLCB0eXBlOiAic3dpdGNoIiwgbGFiZWw6ICLlkIzmraXor5HmlofliLDmj5Dor43lmagiLCBkZWZhdWx0OiB0'
    'cnVlLAogICAgZGVzY3JpcHRpb246ICLlsIblvZPliY3mrYzmm7LnmoTlj4zor63mrYzor43mjqjpgIHliLDmnKzmnLrmj5Do'
    'r43lmajjgIIiLAogIH0sCiAgewogICAga2V5OiAiYXV0b1NhdmVMeXJpY1RvUGxheWVyIiwgdHlwZTogInN3aXRjaCIsIGRl'
    'ZmF1bHQ6IHRydWUsCiAgICBsYWJlbDogIkFJIOe/u+ivkeWQjuiHquWKqOWbnuS8oOiHs+aSreaUvuWZqOatjOivjeW6kyIs'
    'CiAgICBkZXNjcmlwdGlvbjogIuiHquWKqOe/u+ivkeWujOaIkOWQju+8jOmAmui/h+aPkOivjeWZqOWwhuWPjOivrSBUVE1M'
    'IOWGmeWFpeaSreaUvuWZqOacrOWcsOatjOivjeW6k+OAguaJi+WKqOe/u+ivkeWni+e7iOWwneivleWbnuS8oOOAgiIsCiAg'
    'fSwKICB7CiAgICBrZXk6ICJsaW1idXNCcmlkZ2VQb3J0IiwgdHlwZTogIm51bWJlciIsIGxhYmVsOiAi5o+Q6K+N5Zmo56uv'
    '5Y+jIiwgZGVmYXVsdDogMTQ1NjgsIG1pbjogMTAyNCwgbWF4OiA2NTUzNSwKICAgIGRlc2NyaXB0aW9uOiAi5aGr5YaZ5o+Q'
    '6K+N5Zmo55qEIFNQbGF5ZXIg55u06L+e56uv5Y+j44CCIiwKICB9LAogIHsKICAgIGtleTogImF1dG9JbnNpZ2h0RW5hYmxl'
    'ZCIsIHR5cGU6ICJzd2l0Y2giLCBkZWZhdWx0OiBmYWxzZSwKICAgIGxhYmVsOiAi5YiH5q2M6Ieq5Yqo55Sf5oiQIEFJIOat'
    'jOabsuivhOS7tyIsCiAgICBkZXNjcmlwdGlvbjogIuWIh+atjOWQjuiHquWKqOeUn+aIkCAyODDigJM1MDAg5a2XIEFJIOS5'
    'kOivhOW5tue8k+WtmO+8jOWPr+WQjOatpeWIsOahjOmdouWkp+eql+WPo+OAgiIsCiAgfSwKICB7CiAgICBrZXk6ICJpbnNp'
    'Z2h0Tm93VHJpZ2dlciIsIHR5cGU6ICJzd2l0Y2giLCBkZWZhdWx0OiBmYWxzZSwKICAgIGxhYmVsOiAi56uL5Y2z6K+E5Lu3'
    '5b2T5YmN5pKt5pS+5q2M5puy77yI5YiH5o2i5Y2z6K+E77yJIiwKICAgIGRlc2NyaXB0aW9uOiAi5ouo5Yqo5q2k5byA5YWz'
    '56uL5Yi76K+E5Lu35q2j5Zyo5pKt5pS+55qE5q2M5puy77yb5q2M5puy5YiX6KGo5Y+z6ZSu44CMTGltYnVzTHlyaWMgQUkg'
    '6Z+z5LmQ5Yqp5omL44CN5Lit5Lmf5Y+v5oyJ5Y2V5puy6Kem5Y+RIiwKICB9LAogIHsKICAgIGtleTogInN5bmNSZXZpZXdU'
    'b0xpbWJ1cyIsIHR5cGU6ICJzd2l0Y2giLCBkZWZhdWx0OiB0cnVlLAogICAgbGFiZWw6ICLlsIYgQUkg5LmQ6K+E5ZCM5q2l'
    '6Iez5qGM6Z2i5aSn56qX5Y+jIiwKICAgIGRlc2NyaXB0aW9uOiAi5byA5ZCv5ZCO5oqK5a6M5pW05LmQ6K+E5o6o6YCB5Yiw'
    '5o+Q6K+N5Zmo55qE44CMQUkg5LmQ6K+E44CN5qGM6Z2i5aSn56qX5Y+j5bm25YaZ5YWl5Y6G5Y+y6K6w5b2V77yM6ZqP5pe2'
    '5Y+v54K55Ye75Zue55yLIiwKICB9LAogIHsKICAgIGtleTogIm1vb2RGaWx0ZXJFbmFibGVkIiwgdHlwZTogInN3aXRjaCIs'
    'IGxhYmVsOiAiQUkg5rCb5Zu06L+H5rukIiwgZGVmYXVsdDogZmFsc2UsCiAgICBkZXNjcmlwdGlvbjogIuiHquWKqOi3s+i/'
    'h+S4juiuvuWumuawm+WbtOS4jeespueahOabsuebruOAgiIsCiAgfSwKICB7CiAgICBrZXk6ICJtb29kRmlsdGVyUnVsZSIs'
    'IHR5cGU6ICJ0ZXh0IiwgbGFiZWw6ICLmsJvlm7Tov4fmu6Top4TliJkiLCBkZWZhdWx0OiAiIiwKICAgIHBsYWNlaG9sZGVy'
    'OiAi5L6L77ya5LiT5rOo5YaZ5Luj56CB77yM6Lez6L+H5r+A54OI5pGH5ruaL+mHjemHkeWxniIsCiAgICBkZXNjcmlwdGlv'
    'bjogIuaPj+i/sOW4jOacm+S/neeVmeaIlui3s+i/h+eahOmfs+S5kOmjjuagvOOAgiIsCiAgfSwKXTsKY29uc3QgbWVudXMg'
    'PSBbCiAgeyBpZDogImFpX3JlY29tbWVuZF9uZXh0IiwgbGFiZWw6ICJBSSDmjqjojZDnm7jkvLzmrYzmm7Llubbmj5Lmkq0i'
    'IH0sCiAgeyBpZDogImFpX3JlY29tbWVuZF9lbmQiLCBsYWJlbDogIkFJIOaOqOiNkOebuOS8vOatjOabsuW5tui/veWKoOmY'
    'n+WwviIgfSwKICB7IGlkOiAiYWlfdHJhbnNsYXRlX2x5cmljIiwgbGFiZWw6ICJBSSDnv7vor5HlvZPliY3mrYzmm7LmrYzo'
    'r40iIH0sCiAgeyBpZDogImFpX3RyYW5zbGF0ZV9hbmRfc2F2ZSIsIGxhYmVsOiAiQUkg57+76K+R5q2M6K+N5bm25Zue5Lyg'
    '5pKt5pS+5ZmoIiB9LAogIHsgaWQ6ICJhaV9zb25nX2luc2lnaHQiLCBsYWJlbDogIkFJIOatjOabsuivhOS7tyAvIOi1j+ae'
    'kCIgfSwKICB7IGlkOiAiYWlfdGVzdF9jb25uZWN0aW9uIiwgbGFiZWw6ICLmtYvor5UgQUkg5qih5Z6L6L+e6YCa5oCnIiB9'
    'LApdOwpjb25zdCBzZXR0aW5nRGVmaW5pdGlvbnMgPSBuZXcgTWFwKHNldHRpbmdzLm1hcCgoaXRlbSkgPT4gW2l0ZW0ua2V5'
    'LCBpdGVtXSkpOwoKZnVuY3Rpb24gc2V0dGluZyhrZXkpIHsKICBjb25zdCBkZWZpbml0aW9uID0gc2V0dGluZ0RlZmluaXRp'
    'b25zLmdldChrZXkpOwogIGNvbnN0IHZhbHVlID0gc3BsYXllci5nZXRTZXR0aW5nKGtleSk7CiAgaWYgKHR5cGVvZiB2YWx1'
    'ZSAhPT0gdHlwZW9mIGRlZmluaXRpb24uZGVmYXVsdCkgcmV0dXJuIGRlZmluaXRpb24uZGVmYXVsdDsKICBpZiAoZGVmaW5p'
    'dGlvbi50eXBlICE9PSAibnVtYmVyIikgcmV0dXJuIHZhbHVlOwogIHJldHVybiBOdW1iZXIuaXNGaW5pdGUodmFsdWUpCiAg'
    'ICA/IE1hdGgubWluKGRlZmluaXRpb24ubWF4LCBNYXRoLm1heChkZWZpbml0aW9uLm1pbiwgTWF0aC50cnVuYyh2YWx1ZSkp'
    'KQogICAgOiBkZWZpbml0aW9uLmRlZmF1bHQ7Cn0KCmZ1bmN0aW9uIHRleHQodmFsdWUpIHsKICByZXR1cm4gdHlwZW9mIHZh'
    'bHVlID09PSAic3RyaW5nIiA/IHZhbHVlLnRyaW0oKSA6ICIiOwp9CgpmdW5jdGlvbiBub3RpZnkobWVzc2FnZSkgewogIHZv'
    'aWQgc3BsYXllci5ub3RpZnkobWVzc2FnZS5zbGljZSgwLCA0MDApKS5jYXRjaCgoKSA9PiB7fSk7Cn0KCmFzeW5jIGZ1bmN0'
    'aW9uIHJ1bkFzeW5jVGFzayhsYWJlbCwgdGFzaywgcmVwb3J0RmFpbHVyZSA9IHRydWUpIHsKICB0cnkgewogICAgYXdhaXQg'
    'UHJvbWlzZS5yZXNvbHZlKCkudGhlbih0YXNrKTsKICB9IGNhdGNoIChlcnJvcikgewogICAgY29uc3QgbWVzc2FnZSA9IHRh'
    'c2tGYWlsdXJlKGxhYmVsLCBlcnJvcik7CiAgICBzcGxheWVyLmxvZy53YXJuKG1lc3NhZ2UpOwogICAgaWYgKHJlcG9ydEZh'
    'aWx1cmUpIG5vdGlmeShtZXNzYWdlKTsKICB9Cn0KCmZ1bmN0aW9uIHRhc2tGYWlsdXJlKGxhYmVsLCBlcnJvcikgewogIHJl'
    'dHVybiBlcnJvciBpbnN0YW5jZW9mIEFzc2lzdGFudEVycm9yID8gbGFiZWwgKyAi5aSx6LSl77yaIiArIGVycm9yLm1lc3Nh'
    'Z2UgOiBsYWJlbCArICLlpLHotKUiOwp9CgpmdW5jdGlvbiBsYXRlc3RUYXNrKGxhYmVsKSB7CiAgbGV0IHBlbmRpbmcgPSBu'
    'dWxsOwogIGxldCBydW5uaW5nID0gZmFsc2U7CiAgcmV0dXJuIGFzeW5jICh0YXNrKSA9PiB7CiAgICBwZW5kaW5nID0gdGFz'
    'azsKICAgIGlmIChydW5uaW5nKSByZXR1cm47CiAgICBydW5uaW5nID0gdHJ1ZTsKICAgIHRyeSB7CiAgICAgIHdoaWxlIChw'
    'ZW5kaW5nKSB7CiAgICAgICAgY29uc3QgbmV4dCA9IHBlbmRpbmc7CiAgICAgICAgcGVuZGluZyA9IG51bGw7CiAgICAgICAg'
    'YXdhaXQgcnVuQXN5bmNUYXNrKGxhYmVsLCBuZXh0LCBmYWxzZSk7CiAgICAgIH0KICAgIH0gZmluYWxseSB7CiAgICAgIHJ1'
    'bm5pbmcgPSBmYWxzZTsKICAgIH0KICB9Owp9CgpjbGFzcyBBc3Npc3RhbnRFcnJvciBleHRlbmRzIEVycm9yIHt9CgpmdW5j'
    'dGlvbiBtb2RlbENvbmZpZygpIHsKICBjb25zdCBwcm90b2NvbCA9IHNldHRpbmcoInByb3RvY29sIik7CiAgaWYgKHByb3Rv'
    'Y29sICE9PSAib3BlbmFpLWNvbXBhdGlibGUiICYmIHByb3RvY29sICE9PSAiYW50aHJvcGljIikgcmV0dXJuIG51bGw7CiAg'
    'Y29uc3QgYWRkcmVzcyA9IHRleHQoc2V0dGluZygiYmFzZVVybCIpKTsKICBjb25zdCBtb2RlbCA9IHRleHQoc2V0dGluZygi'
    'bW9kZWwiKSk7CiAgY29uc3QgYXBpS2V5ID0gdGV4dChzZXR0aW5nKCJhcGlLZXkiKSk7CiAgaWYgKCFhZGRyZXNzIHx8ICFt'
    'b2RlbCkgcmV0dXJuIG51bGw7CgogIHRyeSB7CiAgICBjb25zdCB1cmwgPSBuZXcgVVJMKGFkZHJlc3MpOwogICAgaWYgKCFb'
    'Imh0dHA6IiwgImh0dHBzOiJdLmluY2x1ZGVzKHVybC5wcm90b2NvbCkgfHwgdXJsLnVzZXJuYW1lIHx8IHVybC5wYXNzd29y'
    'ZCkgcmV0dXJuIG51bGw7CiAgICBjb25zdCBsb29wYmFjayA9IC9eaHR0cHM/OlwvXC8oPzoxMjdcLjBcLjBcLjF8bG9jYWxo'
    'b3N0fFxbOjoxXF0pKD86OlxkKyk/KD86Wy8/I118JCkvaS50ZXN0KGFkZHJlc3MpOwogICAgaWYgKHVybC5wcm90b2NvbCA9'
    'PT0gImh0dHA6IiAmJiAhbG9vcGJhY2spIHsKICAgICAgcmV0dXJuIHsgZXJyb3I6ICLpnZ7mnKzmnLrlnLDlnYDor7fkvb/n'
    'lKggaHR0cHM6Ly8g5Y2P6K6u5Lul5L+d5oqkIEFQSSBLZXkiIH07CiAgICB9CiAgICBpZiAoIWFwaUtleSAmJiAocHJvdG9j'
    'b2wgPT09ICJhbnRocm9waWMiIHx8ICFsb29wYmFjaykpIHJldHVybiBudWxsOwogICAgY29uc3Qgc3VmZml4ID0gcHJvdG9j'
    'b2wgPT09ICJhbnRocm9waWMiID8gIi9tZXNzYWdlcyIgOiAiL2NoYXQvY29tcGxldGlvbnMiOwogICAgY29uc3QgYmFzZVBh'
    'dGggPSB1cmwucGF0aG5hbWUucmVwbGFjZSgvXC8rJC8sICIiKTsKICAgIHVybC5wYXRobmFtZSA9IGJhc2VQYXRoLmVuZHNX'
    'aXRoKHN1ZmZpeCkgPyBiYXNlUGF0aCA6IGJhc2VQYXRoICsgc3VmZml4OwogICAgdXJsLmhhc2ggPSAiIjsKICAgIHJldHVy'
    'biB7IHByb3RvY29sLCBlbmRwb2ludDogdXJsLmhyZWYsIG1vZGVsLCBhcGlLZXksIHRpbWVvdXRTZWM6IHNldHRpbmcoInJl'
    'cXVlc3RUaW1lb3V0U2VjIikgfTsKICB9IGNhdGNoIHsKICAgIHJldHVybiBudWxsOwogIH0KfQoKZnVuY3Rpb24gc3RyaXBU'
    'aGlua2luZyh2YWx1ZSkgewogIGNvbnN0IHZpc2libGUgPSBbXTsKICBsZXQgZGVwdGggPSAwOwogIGxldCBzdGFydCA9IDA7'
    'CiAgZm9yIChjb25zdCB0YWcgb2YgdmFsdWUubWF0Y2hBbGwoLzxcLz90aGlua1xiW148Pl0qPi9naSkpIHsKICAgIGlmICh0'
    'YWdbMF1bMV0gIT09ICIvIikgewogICAgICBpZiAoZGVwdGggPT09IDApIHZpc2libGUucHVzaCh2YWx1ZS5zbGljZShzdGFy'
    'dCwgdGFnLmluZGV4KSk7CiAgICAgIGRlcHRoICs9IDE7CiAgICB9IGVsc2UgaWYgKGRlcHRoID4gMCAmJiAtLWRlcHRoID09'
    'PSAwKSB7CiAgICAgIHN0YXJ0ID0gdGFnLmluZGV4ICsgdGFnWzBdLmxlbmd0aDsKICAgIH0KICB9CiAgaWYgKGRlcHRoID09'
    'PSAwKSB2aXNpYmxlLnB1c2godmFsdWUuc2xpY2Uoc3RhcnQpKTsKICByZXR1cm4geyBjb250ZW50OiB2aXNpYmxlLmpvaW4o'
    'IiIpLnRyaW0oKSwgdW5maW5pc2hlZFRoaW5raW5nOiBkZXB0aCA+IDAgfTsKfQoKZnVuY3Rpb24gbW9kZWxUZXh0KGNvbnRl'
    'bnQpIHsKICBpZiAoQXJyYXkuaXNBcnJheShjb250ZW50KSkgewogICAgY29uc3QgcGFydHMgPSBbXTsKICAgIGxldCBsZW5n'
    'dGggPSAwOwogICAgZm9yIChjb25zdCBwYXJ0IG9mIGNvbnRlbnQpIHsKICAgICAgY29uc3QgdmFsdWUgPSB0eXBlb2YgcGFy'
    'dCA9PT0gInN0cmluZyIgPyBwYXJ0IDogKCFwYXJ0Py50eXBlIHx8IHBhcnQudHlwZSA9PT0gInRleHQiKSAmJiBwYXJ0Py50'
    'ZXh0OwogICAgICBpZiAodHlwZW9mIHZhbHVlICE9PSAic3RyaW5nIiB8fCAhdmFsdWUpIGNvbnRpbnVlOwogICAgICBsZW5n'
    'dGggKz0gdmFsdWUubGVuZ3RoOwogICAgICBpZiAobGVuZ3RoID4gTUFYX01PREVMX1RFWFQpIHRocm93IG5ldyBBc3Npc3Rh'
    'bnRFcnJvcigi5qih5Z6L5ZON5bqU5q2j5paH6L+H6ZW/Iik7CiAgICAgIHBhcnRzLnB1c2godmFsdWUpOwogICAgfQogICAg'
    'Y29udGVudCA9IHBhcnRzLmpvaW4oIiIpOwogIH0KICBpZiAodHlwZW9mIGNvbnRlbnQgPT09ICJzdHJpbmciICYmIGNvbnRl'
    'bnQubGVuZ3RoID4gTUFYX01PREVMX1RFWFQpIHsKICAgIHRocm93IG5ldyBBc3Npc3RhbnRFcnJvcigi5qih5Z6L5ZON5bqU'
    '5q2j5paH6L+H6ZW/Iik7CiAgfQogIHJldHVybiBzdHJpcFRoaW5raW5nKHRleHQoY29udGVudCkpOwp9CgpmdW5jdGlvbiBy'
    'ZXNwb25zZU9iamVjdChib2R5KSB7CiAgaWYgKHR5cGVvZiBib2R5ICE9PSAic3RyaW5nIikgcmV0dXJuIGJvZHk7CiAgLy8g'
    'TGVhdmUgc3BhY2UgZm9yIEpTT04gZW52ZWxvcGVzLCBlc2NhcGVkIGNoYXJhY3RlcnMgYW5kIHNlcGFyYXRlIHJlYXNvbmlu'
    'ZyBmaWVsZHMuCiAgaWYgKGJvZHkubGVuZ3RoID4gTUFYX01PREVMX1RFWFQgKiA4KSB0aHJvdyBuZXcgQXNzaXN0YW50RXJy'
    'b3IoIuaooeWei+WTjeW6lOato+aWh+i/h+mVvyIpOwogIHRyeSB7CiAgICByZXR1cm4gSlNPTi5wYXJzZShib2R5KTsKICB9'
    'IGNhdGNoIHsKICAgIHJldHVybiBudWxsOwogIH0KfQoKZnVuY3Rpb24gZmV0Y2hNb2RlbCh1cmwsIG9wdGlvbnMpIHsKICBp'
    'ZiAodHlwZW9mIHNwbGF5ZXIubmV0d29yaz8uZmV0Y2ggPT09ICJmdW5jdGlvbiIpIHJldHVybiBzcGxheWVyLm5ldHdvcmsu'
    'ZmV0Y2godXJsLCBvcHRpb25zKTsKICByZXR1cm4gc3BsYXllci5yZXF1ZXN0KHVybCwgb3B0aW9ucyk7Cn0KCmFzeW5jIGZ1'
    'bmN0aW9uIGFza01vZGVsKGNvbmZpZywgc3lzdGVtLCB1c2VyRGF0YSwgbWF4VG9rZW5zLCBpc1N0aWxsVmFsaWQgPSAoKSA9'
    'PiB0cnVlKSB7CiAgY29uc3QgYW50aHJvcGljID0gY29uZmlnLnByb3RvY29sID09PSAiYW50aHJvcGljIjsKICBjb25zdCBj'
    'b25maWd1cmVkTWF4ID0gc2V0dGluZygibWF4T3V0cHV0VG9rZW5zIik7CiAgY29uc3QgaGVhZGVycyA9IHsgIkNvbnRlbnQt'
    'VHlwZSI6ICJhcHBsaWNhdGlvbi9qc29uIiB9OwogIGNvbnN0IHVzZXJNZXNzYWdlID0geyByb2xlOiAidXNlciIsIGNvbnRl'
    'bnQ6IEpTT04uc3RyaW5naWZ5KHVzZXJEYXRhKSB9OwogIGNvbnN0IGJvZHkgPSB7IG1vZGVsOiBjb25maWcubW9kZWwgfTsK'
    'ICBpZiAoYW50aHJvcGljKSB7CiAgICBoZWFkZXJzWyJ4LWFwaS1rZXkiXSA9IGNvbmZpZy5hcGlLZXk7CiAgICBoZWFkZXJz'
    'WyJhbnRocm9waWMtdmVyc2lvbiJdID0gIjIwMjMtMDYtMDEiOwogICAgYm9keS5zeXN0ZW0gPSBzeXN0ZW07CiAgICBib2R5'
    'Lm1lc3NhZ2VzID0gW3VzZXJNZXNzYWdlXTsKICAgIGJvZHkubWF4X3Rva2VucyA9IGNvbmZpZ3VyZWRNYXggPiAwID8gY29u'
    'ZmlndXJlZE1heCA6IE1hdGgubWF4KG1heFRva2VucywgODE5Mik7CiAgfSBlbHNlIHsKICAgIGlmIChjb25maWcuYXBpS2V5'
    'KSBoZWFkZXJzLkF1dGhvcml6YXRpb24gPSAiQmVhcmVyICIgKyBjb25maWcuYXBpS2V5OwogICAgYm9keS5tZXNzYWdlcyA9'
    'IFt7IHJvbGU6ICJzeXN0ZW0iLCBjb250ZW50OiBzeXN0ZW0gfSwgdXNlck1lc3NhZ2VdOwogICAgaWYgKGNvbmZpZ3VyZWRN'
    'YXggPiAwKSBib2R5Lm1heF90b2tlbnMgPSBjb25maWd1cmVkTWF4OwogIH0KCiAgaWYgKCFpc1N0aWxsVmFsaWQoKSkgcmV0'
    'dXJuOwogIGxldCByZXNwb25zZSwgZmFsbGJhY2sgPSBmYWxzZTsKICB0cnkgewogICAgaWYgKGNvbmZpZy50aW1lb3V0U2Vj'
    'ID4gNjApIHsKICAgICAgcmVzcG9uc2UgPSBhd2FpdCByZWxheU1vZGVsUmVxdWVzdChjb25maWcsIGhlYWRlcnMsIGJvZHks'
    'IGlzU3RpbGxWYWxpZCk7CiAgICAgIGZhbGxiYWNrID0gcmVzcG9uc2UgPT09IG51bGw7CiAgICB9CiAgICBpZiAoIWlzU3Rp'
    'bGxWYWxpZCgpKSByZXR1cm47CiAgICBpZiAoY29uZmlnLnRpbWVvdXRTZWMgPD0gNjAgfHwgZmFsbGJhY2spIHsKICAgICAg'
    'cmVzcG9uc2UgPSBhd2FpdCBmZXRjaE1vZGVsKGNvbmZpZy5lbmRwb2ludCwgewogICAgICAgIG1ldGhvZDogIlBPU1QiLCBo'
    'ZWFkZXJzLCBib2R5OiBKU09OLnN0cmluZ2lmeShib2R5KSwgcmVzcG9uc2VUeXBlOiAianNvbiIsCiAgICAgICAgdGltZW91'
    'dDogTWF0aC5taW4oY29uZmlnLnRpbWVvdXRTZWMsIDYwKSAqIDEwMDAsCiAgICAgIH0pOwogICAgfQogIH0gY2F0Y2ggKGVy'
    'cm9yKSB7CiAgICBpZiAoIWlzU3RpbGxWYWxpZCgpKSByZXR1cm47CiAgICBpZiAoZXJyb3IgaW5zdGFuY2VvZiBBc3Npc3Rh'
    'bnRFcnJvcikgdGhyb3cgZXJyb3I7CiAgICB0aHJvdyBuZXcgQXNzaXN0YW50RXJyb3IoIuaXoOazlei/nuaOpeaooeWei+ac'
    'jeWKoeaIluivt+axgui2heaXtiIgKwogICAgICAoZmFsbGJhY2sgPyAi77yI5o+Q6K+N5Zmo5pyq6L+e5o6l5pe25Y+X5pKt'
    '5pS+5ZmoIDYwIOenkuS4iumZkOmZkOWItu+8iSIgOiAiIikpOwogIH0KICBjb25zdCBzdGF0dXMgPSByZXNwb25zZT8uc3Rh'
    'dHVzOwogIGlmICghTnVtYmVyLmlzSW50ZWdlcihzdGF0dXMpKSB0aHJvdyBuZXcgQXNzaXN0YW50RXJyb3IoIuaooeWei+ac'
    'jeWKoeacqui/lOWbnuacieaViOeahCBIVFRQIOeKtuaAgSIpOwogIGlmIChzdGF0dXMgPCAyMDAgfHwgc3RhdHVzID49IDMw'
    'MCkgewogICAgdGhyb3cgbmV3IEFzc2lzdGFudEVycm9yKCLmqKHlnovmnI3liqHov5Tlm54gSFRUUCAiICsgc3RhdHVzKTsK'
    'ICB9CiAgY29uc3QgcGF5bG9hZCA9IHJlc3BvbnNlT2JqZWN0KHJlc3BvbnNlLmJvZHkpOwogIGNvbnN0IGNob2ljZSA9IHBh'
    'eWxvYWQ/LmNob2ljZXM/LlswXTsKICBjb25zdCBjYW5kaWRhdGVzID0gW2Nob2ljZT8ubWVzc2FnZT8uY29udGVudCwgY2hv'
    'aWNlPy50ZXh0LCBwYXlsb2FkPy5vdXRwdXRfdGV4dF07CiAgaWYgKGFudGhyb3BpYykgY2FuZGlkYXRlcy51bnNoaWZ0KHBh'
    'eWxvYWQ/LmNvbnRlbnQpOwogIGxldCB1bmZpbmlzaGVkVGhpbmtpbmcgPSBmYWxzZTsKICBmb3IgKGNvbnN0IGNhbmRpZGF0'
    'ZSBvZiBjYW5kaWRhdGVzKSB7CiAgICBjb25zdCByZXN1bHQgPSBtb2RlbFRleHQoY2FuZGlkYXRlKTsKICAgIGlmIChyZXN1'
    'bHQuY29udGVudCkgcmV0dXJuIHJlc3VsdC5jb250ZW50OwogICAgdW5maW5pc2hlZFRoaW5raW5nIHx8PSByZXN1bHQudW5m'
    'aW5pc2hlZFRoaW5raW5nOwogIH0KCiAgY29uc3QgZmluaXNoUmVhc29uID0gWyJsZW5ndGgiLCAic3RvcCIsICJ0b29sX2Nh'
    'bGxzIiwgImZ1bmN0aW9uX2NhbGwiLCAiY29udGVudF9maWx0ZXIiXQogICAgLmluY2x1ZGVzKGNob2ljZT8uZmluaXNoX3Jl'
    'YXNvbikgPyBjaG9pY2UuZmluaXNoX3JlYXNvbiA6ICJ1bmtub3duIjsKICBjb25zdCBmaWVsZHMgPSBwYXlsb2FkICYmIHR5'
    'cGVvZiBwYXlsb2FkID09PSAib2JqZWN0IiAmJiAhQXJyYXkuaXNBcnJheShwYXlsb2FkKQogICAgPyBPYmplY3Qua2V5cyhw'
    'YXlsb2FkKS5zbGljZSgwLCAxNikubWFwKChrZXkpID0+IHsKICAgICAgY29uc3Qgc2Vuc2l0aXZlID0gL14oYXV0aG9yaXph'
    'dGlvbnwoPzp4W18tXT8pP2FwaVtfLV0/a2V5fCg/OnJlcXVlc3RbXy1dP3xyZXNwb25zZVtfLV0/KT9oZWFkZXJzKSQvaS50'
    'ZXN0KGtleSk7CiAgICAgIHJldHVybiAhc2Vuc2l0aXZlICYmIC9eW2EtekEtWl1bYS16QS1aMC05X117MCwzOX0kLy50ZXN0'
    'KGtleSkgJiYKICAgICAgICAhKGNvbmZpZy5hcGlLZXkgJiYga2V5LmluY2x1ZGVzKGNvbmZpZy5hcGlLZXkpKSA/IGtleSA6'
    'ICJb5bey55yB55WlXSI7CiAgICB9KSA6IFtdOwogIHNwbGF5ZXIubG9nLndhcm4oIuaooeWei+WTjeW6lOe8uuWwkeato+aW'
    'hyDCtyBzdGF0dXM9IiArIHN0YXR1cyArICIgwrcgZmluaXNoX3JlYXNvbj0iICsgZmluaXNoUmVhc29uICsKICAgICIgwrcg'
    '6aG25bGC5a2X5q61PSIgKyAoZmllbGRzLmpvaW4oIiwgIikgfHwgIuaXoCIpKTsKICBpZiAoZmluaXNoUmVhc29uID09PSAi'
    'bGVuZ3RoIiB8fCB1bmZpbmlzaGVkVGhpbmtpbmcpIHsKICAgIHRocm93IG5ldyBBc3Npc3RhbnRFcnJvcigi5qih5Z6L5Zyo'
    '5oCd6ICD6Zi25q616ICX5bC96L6T5Ye66ZW/5bqm5LiK6ZmQ77yM5pyq5Lqn5Ye65q2j5paH77yI5Y+v5o2i6Z2e5oCd6ICD'
    '5qih5Z6L5oiW5pS+5a695pyN5Yqh56uv5LiK6ZmQ77yJIik7CiAgfQogIHRocm93IG5ldyBBc3Npc3RhbnRFcnJvcigi5qih'
    '5Z6L5pyq6L+U5Zue5paH5pysIik7Cn0KCmZ1bmN0aW9uIHBhcnNlTW9kZWxKc29uKHZhbHVlLCBtYXRjaGVzKSB7CiAgY29u'
    'c3QgYnVkZ2V0ID0geyByZW1haW5pbmc6IDMyIH07CiAgLy8gRmVuY2VzIGFsc28gZGVsaW1pdCBmYWlsZWQgcHJvc2UgZnJh'
    'Z21lbnRzIGZyb20gYSBsYXRlciBKU09OIGJsb2NrLgogIGZvciAoY29uc3Qgc2VjdGlvbiBvZiB2YWx1ZS5zcGxpdCgvXltc'
    'dCBdKmBgYCg/Ompzb24pP1tcdCBdKlxyPyQvZ2ltKSkgewogICAgY29uc3QgcGFyc2VkID0gc2Nhbk1vZGVsSnNvbihzZWN0'
    'aW9uLCBtYXRjaGVzLCBidWRnZXQpOwogICAgaWYgKHBhcnNlZCAhPT0gdW5kZWZpbmVkKSByZXR1cm4gcGFyc2VkOwogICAg'
    'aWYgKGJ1ZGdldC5yZW1haW5pbmcgPD0gMCkgYnJlYWs7CiAgfQogIHRocm93IG5ldyBBc3Npc3RhbnRFcnJvcigi5qih5Z6L'
    '5pyq6L+U5Zue5omA6ZyA55qEIEpTT04g5pWw5o2uIik7Cn0KCmZ1bmN0aW9uIHNjYW5Nb2RlbEpzb24odmFsdWUsIG1hdGNo'
    'ZXMsIGJ1ZGdldCkgewogIGNvbnN0IGNsb3NpbmcgPSBbXTsKICBsZXQgc3RhcnQgPSAtMTsKICBsZXQgcXVvdGVkID0gZmFs'
    'c2U7CiAgbGV0IGVzY2FwZWQgPSBmYWxzZTsKICBmb3IgKGxldCBpbmRleCA9IDA7IGluZGV4IDwgdmFsdWUubGVuZ3RoOyBp'
    'bmRleCArPSAxKSB7CiAgICBjb25zdCBjaGFyID0gdmFsdWVbaW5kZXhdOwogICAgaWYgKHN0YXJ0IDwgMCkgewogICAgICBp'
    'ZiAoY2hhciAhPT0gInsiICYmIGNoYXIgIT09ICJbIikgY29udGludWU7CiAgICAgIGlmIChidWRnZXQucmVtYWluaW5nLS0g'
    'PD0gMCkgcmV0dXJuIHVuZGVmaW5lZDsKICAgICAgbGV0IGZpcnN0ID0gaW5kZXggKyAxOwogICAgICB3aGlsZSAoL1xzLy50'
    'ZXN0KHZhbHVlW2ZpcnN0XSA/PyAiIikpIGZpcnN0ICs9IDE7CiAgICAgIGNvbnN0IG5leHQgPSB2YWx1ZVtmaXJzdF0gPz8g'
    'IiI7CiAgICAgIC8vIElnbm9yZSBwcm9zZSBzdWNoIGFzIFvor7TmmI5dIHdpdGhvdXQgdHJlYXRpbmcgbGF0ZXIgSlNPTiBh'
    'cyBuZXN0ZWQuCiAgICAgIGlmICghKGNoYXIgPT09ICJ7IiA/IC9bIn1dLyA6IC9bXFt7IlxdMC05dGZuLV0vKS50ZXN0KG5l'
    'eHQpKSB7CiAgICAgICAgaW5kZXggPSBmaXJzdCAtIDE7CiAgICAgICAgY29udGludWU7CiAgICAgIH0KICAgICAgc3RhcnQg'
    'PSBpbmRleDsKICAgICAgY2xvc2luZy5wdXNoKGNoYXIgPT09ICJ7IiA/ICJ9IiA6ICJdIik7CiAgICB9IGVsc2UgaWYgKHF1'
    'b3RlZCkgewogICAgICBpZiAoZXNjYXBlZCkgZXNjYXBlZCA9IGZhbHNlOwogICAgICBlbHNlIGlmIChjaGFyID09PSAiXFwi'
    'KSBlc2NhcGVkID0gdHJ1ZTsKICAgICAgZWxzZSBpZiAoY2hhciA9PT0gJyInKSBxdW90ZWQgPSBmYWxzZTsKICAgIH0gZWxz'
    'ZSBpZiAoY2hhciA9PT0gJyInKSB7CiAgICAgIHF1b3RlZCA9IHRydWU7CiAgICB9IGVsc2UgaWYgKGNoYXIgPT09ICJ7IiB8'
    'fCBjaGFyID09PSAiWyIpIHsKICAgICAgY2xvc2luZy5wdXNoKGNoYXIgPT09ICJ7IiA/ICJ9IiA6ICJdIik7CiAgICB9IGVs'
    'c2UgaWYgKGNoYXIgPT09ICJ9IiB8fCBjaGFyID09PSAiXSIpIHsKICAgICAgaWYgKGNoYXIgPT09IGNsb3NpbmcucG9wKCkp'
    'IHsKICAgICAgICBpZiAoY2xvc2luZy5sZW5ndGgpIGNvbnRpbnVlOwogICAgICAgIHRyeSB7CiAgICAgICAgICBjb25zdCBw'
    'YXJzZWQgPSBKU09OLnBhcnNlKHZhbHVlLnNsaWNlKHN0YXJ0LCBpbmRleCArIDEpKTsKICAgICAgICAgIGlmIChtYXRjaGVz'
    'KHBhcnNlZCkpIHJldHVybiBwYXJzZWQ7CiAgICAgICAgfSBjYXRjaCB7CiAgICAgICAgICAvLyBSZXN1bWUgYWZ0ZXIgdGhp'
    'cyBtYWxmb3JtZWQgY2FuZGlkYXRlLgogICAgICAgIH0KICAgICAgfQogICAgICBjbG9zaW5nLmxlbmd0aCA9IDA7CiAgICAg'
    'IHN0YXJ0ID0gLTE7CiAgICB9CiAgfQogIHJldHVybiB1bmRlZmluZWQ7Cn0KCmZ1bmN0aW9uIHRyYWNrS2V5KHRyYWNrKSB7'
    'CiAgY29uc3QgaWQgPSBTdHJpbmcodHJhY2s/LmlkID8/ICIiKS50cmltKCk7CiAgaWYgKGlkKSByZXR1cm4gImlkOiIgKyBp'
    'ZDsKICBmb3IgKGNvbnN0IGZpZWxkIG9mIFsicGF0aCIsICJmaWxlUGF0aCIsICJmaWxlX3BhdGgiLCAibG9jYWxQYXRoIl0p'
    'IHsKICAgIGNvbnN0IHBhdGggPSB0ZXh0KHRyYWNrPy5bZmllbGRdKTsKICAgIGlmIChwYXRoKSByZXR1cm4gInBhdGg6IiAr'
    'IHBhdGgucmVwbGFjZSgvXFwvZywgIi8iKTsKICB9CiAgcmV0dXJuICIiOwp9CgovLyBLZWVwIGJyaWRnZSBwcm90b2NvbCBJ'
    'RHMgc3RhYmxlLiBDYWNoZSBlbnRyaWVzIGFuZCBydW5uaW5nIGpvYnMgbXVzdCBhbHNvIGRpc3Rpbmd1aXNoIHByb3ZpZGVy'
    'cy4KZnVuY3Rpb24gc29uZ0tleSh0cmFjaykgewogIGNvbnN0IHJhdyA9IHRyYWNrS2V5KHRyYWNrKTsKICBpZiAoIXJhdyB8'
    'fCByYXcuc3RhcnRzV2l0aCgicGF0aDoiKSkgcmV0dXJuIHJhdzsKICByZXR1cm4gInNyYzoiICsgZW5jb2RlVVJJQ29tcG9u'
    'ZW50KFN0cmluZyh0cmFjaz8uc291cmNlID8/ICIiKS50cmltKCkudG9Mb3dlckNhc2UoKSkgKyAifCIgKyByYXc7Cn0KCmZ1'
    'bmN0aW9uIG11c2ljSW5mbyh0cmFjaykgewogIGNvbnN0IGFydGlzdHMgPSBBcnJheS5pc0FycmF5KHRyYWNrPy5hcnRpc3Rz'
    'KQogICAgPyB0cmFjay5hcnRpc3RzLm1hcCgoYXJ0aXN0KSA9PiB0ZXh0KGFydGlzdD8ubmFtZSA/PyBhcnRpc3QpKS5maWx0'
    'ZXIoQm9vbGVhbikKICAgIDogW107CiAgcmV0dXJuIHsKICAgIHRpdGxlOiB0ZXh0KHRyYWNrPy50aXRsZSkgfHwgdGV4dCh0'
    'cmFjaz8ubmFtZSksCiAgICBhcnRpc3Q6IGFydGlzdHMuam9pbigiIC8gIikgfHwgdGV4dCh0cmFjaz8uYXJ0aXN0KSB8fCB0'
    'ZXh0KHRyYWNrPy5zaW5nZXIpLAogICAgYWxidW06IHRleHQodHJhY2s/LmFsYnVtPy5uYW1lID8/IHRyYWNrPy5hbGJ1bSks'
    'CiAgfTsKfQoKZnVuY3Rpb24gbm9ybWFsaXplKHZhbHVlKSB7CiAgcmV0dXJuIHZhbHVlLm5vcm1hbGl6ZSgiTkZLQyIpLnRv'
    'TG93ZXJDYXNlKCkucmVwbGFjZSgvW15ccHtMfVxwe059XSsvZ3UsICIiKTsKfQoKZnVuY3Rpb24gc29uZ0lkZW50aXR5KHNv'
    'bmcpIHsKICByZXR1cm4gewogICAgdGl0bGU6IG5vcm1hbGl6ZShzb25nLnRpdGxlKSwKICAgIGFydGlzdHM6IHNvbmcuYXJ0'
    'aXN0Lm5vcm1hbGl6ZSgiTkZLQyIpLnNwbGl0KC9ccyooPzpbL+OAgTss77yMXXxccysmXHMrKVxzKi8pLm1hcChub3JtYWxp'
    'emUpLmZpbHRlcihCb29sZWFuKSwKICB9Owp9CgpmdW5jdGlvbiBhcnRpc3RPdmVybGFwKGxlZnQsIHJpZ2h0KSB7CiAgcmV0'
    'dXJuIGxlZnQuYXJ0aXN0cy5zb21lKChhcnRpc3QpID0+IHJpZ2h0LmFydGlzdHMuaW5jbHVkZXMoYXJ0aXN0KSk7Cn0KCmZ1'
    'bmN0aW9uIHNhbWVTb25nKGxlZnQsIHJpZ2h0KSB7CiAgcmV0dXJuIGxlZnQudGl0bGUgJiYgbGVmdC50aXRsZSA9PT0gcmln'
    'aHQudGl0bGUgJiYKICAgICghbGVmdC5hcnRpc3RzLmxlbmd0aCB8fCAhcmlnaHQuYXJ0aXN0cy5sZW5ndGggfHwgYXJ0aXN0'
    'T3ZlcmxhcChsZWZ0LCByaWdodCkpOwp9CgpmdW5jdGlvbiBxdWV1ZUlkZW50aXR5KHRyYWNrKSB7CiAgY29uc3Qga2V5ID0g'
    'dHJhY2tLZXkodHJhY2spOwogIHJldHVybiB7IGtleToga2V5ICYmIFN0cmluZyh0cmFjay5zb3VyY2UgPz8gIiIpICsgIlxu'
    'IiArIGtleSwgc29uZzogc29uZ0lkZW50aXR5KG11c2ljSW5mbyh0cmFjaykpIH07Cn0KCmZ1bmN0aW9uIGlzUXVldWVkKGNh'
    'bmRpZGF0ZSwgZXhjbHVzaW9ucykgewogIHJldHVybiBleGNsdXNpb25zLnNvbWUoKHsga2V5LCBzb25nIH0pID0+IChrZXkg'
    'JiYga2V5ID09PSBjYW5kaWRhdGUua2V5KSB8fCBzYW1lU29uZyhzb25nLCBjYW5kaWRhdGUuc29uZykpOwp9CgpmdW5jdGlv'
    'biBtYXRjaFNjb3JlKHdhbnRlZCwgZm91bmQpIHsKICBpZiAoIXdhbnRlZC50aXRsZSB8fCAhZm91bmQudGl0bGUpIHJldHVy'
    'biAwOwogIGNvbnN0IGhhc0FydGlzdCA9IHdhbnRlZC5hcnRpc3RzLmxlbmd0aCAmJiBmb3VuZC5hcnRpc3RzLmxlbmd0aDsK'
    'ICBjb25zdCBhcnRpc3RNYXRjaCA9IGhhc0FydGlzdCAmJiBhcnRpc3RPdmVybGFwKHdhbnRlZCwgZm91bmQpOwogIGlmICho'
    'YXNBcnRpc3QgJiYgIWFydGlzdE1hdGNoKSByZXR1cm4gMDsKICBpZiAod2FudGVkLnRpdGxlID09PSBmb3VuZC50aXRsZSkg'
    'cmV0dXJuIGFydGlzdE1hdGNoID8gMjAgOiAxMDsKICBjb25zdCBwYXJ0aWFsVGl0bGUgPSBNYXRoLm1pbih3YW50ZWQudGl0'
    'bGUubGVuZ3RoLCBmb3VuZC50aXRsZS5sZW5ndGgpID49IDMgJiYKICAgIChmb3VuZC50aXRsZS5pbmNsdWRlcyh3YW50ZWQu'
    'dGl0bGUpIHx8IHdhbnRlZC50aXRsZS5pbmNsdWRlcyhmb3VuZC50aXRsZSkpOwogIHJldHVybiBhcnRpc3RNYXRjaCAmJiBw'
    'YXJ0aWFsVGl0bGUgPyA1IDogMDsKfQoKZnVuY3Rpb24gY3JlYXRlQ2FjaGUoc3RvcmFnZUtleSwgY2FwYWNpdHkpIHsKICBs'
    'ZXQgZW50cmllczsKICBsZXQgbG9hZGVkOwogIGxldCB3cml0ZXMgPSBQcm9taXNlLnJlc29sdmUoKTsKICBjb25zdCBwZW5k'
    'aW5nID0gbmV3IE1hcCgpOwoKICBmdW5jdGlvbiBsb2FkKCkgewogICAgbG9hZGVkID8/PSBzcGxheWVyLnN0b3JhZ2UuZ2V0'
    'KHN0b3JhZ2VLZXkpLnRoZW4oKGRhdGEpID0+IHsKICAgICAgZW50cmllcyA9IG5ldyBNYXAoQXJyYXkuaXNBcnJheShkYXRh'
    'KSA/IGRhdGEuZmlsdGVyKChpdGVtKSA9PgogICAgICAgIEFycmF5LmlzQXJyYXkoaXRlbSkgJiYgdHlwZW9mIGl0ZW1bMF0g'
    'PT09ICJzdHJpbmciICYmIGl0ZW1bMV0gIT0gbnVsbCwKICAgICAgKS5zbGljZSgtY2FwYWNpdHkpIDogW10pOwogICAgfSku'
    'Y2F0Y2goKCkgPT4gewogICAgICBzcGxheWVyLmxvZy53YXJuKCLml6Dms5Xor7vlj5YgQUkg57yT5a2YICIgKyBzdG9yYWdl'
    'S2V5KTsKICAgICAgZW50cmllcyA9IG5ldyBNYXAoKTsKICAgIH0pOwogICAgcmV0dXJuIGxvYWRlZDsKICB9CgogIGZ1bmN0'
    'aW9uIHJlbWVtYmVyKGtleSwgdmFsdWUpIHsKICAgIGVudHJpZXMuZGVsZXRlKGtleSk7CiAgICBlbnRyaWVzLnNldChrZXks'
    'IHZhbHVlKTsKICAgIHdoaWxlIChlbnRyaWVzLnNpemUgPiBjYXBhY2l0eSkgZW50cmllcy5kZWxldGUoZW50cmllcy5rZXlz'
    'KCkubmV4dCgpLnZhbHVlKTsKICAgIGNvbnN0IHNuYXBzaG90ID0gQXJyYXkuZnJvbShlbnRyaWVzKTsKICAgIC8vIFBlcnNp'
    'c3QgaW4gYWNjZXNzIG9yZGVyIGV2ZW4gd2hlbiBzZXZlcmFsIGpvYnMgdXBkYXRlIHRoZSBzYW1lIGNhY2hlLgogICAgd3Jp'
    'dGVzID0gd3JpdGVzLnRoZW4oKCkgPT4gc3BsYXllci5zdG9yYWdlLnNldChzdG9yYWdlS2V5LCBzbmFwc2hvdCkpLmNhdGNo'
    'KCgpID0+IHsKICAgICAgc3BsYXllci5sb2cud2Fybigi5peg5rOV5L+d5a2YIEFJIOe8k+WtmCAiICsgc3RvcmFnZUtleSk7'
    'CiAgICB9KTsKICAgIHJldHVybiB3cml0ZXM7CiAgfQoKICBhc3luYyBmdW5jdGlvbiBnZXQoa2V5LCBtYXRjaGVzID0gKCkg'
    'PT4gdHJ1ZSkgewogICAgYXdhaXQgbG9hZCgpOwogICAgY29uc3QgdmFsdWUgPSBlbnRyaWVzLmdldChrZXkpOwogICAgaWYg'
    'KHZhbHVlID09IG51bGwgfHwgIW1hdGNoZXModmFsdWUpKSByZXR1cm4gdW5kZWZpbmVkOwogICAgaWYgKEFycmF5LmZyb20o'
    'ZW50cmllcy5rZXlzKCkpLmF0KC0xKSAhPT0ga2V5KSB2b2lkIHJlbWVtYmVyKGtleSwgdmFsdWUpOwogICAgcmV0dXJuIHZh'
    'bHVlOwogIH0KCiAgYXN5bmMgZnVuY3Rpb24gZ2V0T3JDcmVhdGUoa2V5LCBwcm9kdWNlLCB7IGZvcmNlUmVmcmVzaCA9IGZh'
    'bHNlIH0gPSB7fSkgewogICAgaWYgKGZvcmNlUmVmcmVzaCkgewogICAgICBhd2FpdCBsb2FkKCk7CiAgICB9IGVsc2Ugewog'
    'ICAgICBpZiAocGVuZGluZy5oYXMoa2V5KSkgcmV0dXJuIHBlbmRpbmcuZ2V0KGtleSk7CiAgICAgIGNvbnN0IGNhY2hlZCA9'
    'IGF3YWl0IGdldChrZXkpOwogICAgICBpZiAocGVuZGluZy5oYXMoa2V5KSkgcmV0dXJuIHBlbmRpbmcuZ2V0KGtleSk7CiAg'
    'ICAgIGlmIChjYWNoZWQgIT09IHVuZGVmaW5lZCkgcmV0dXJuIGNhY2hlZDsKICAgIH0KICAgIGNvbnN0IGpvYiA9IFByb21p'
    'c2UucmVzb2x2ZSgpLnRoZW4ocHJvZHVjZSkudGhlbihhc3luYyAodmFsdWUpID0+IHsKICAgICAgaWYgKHBlbmRpbmcuZ2V0'
    'KGtleSkgIT09IGpvYikgcmV0dXJuOwogICAgICBpZiAodmFsdWUgIT09IHVuZGVmaW5lZCkgYXdhaXQgcmVtZW1iZXIoa2V5'
    'LCB2YWx1ZSk7CiAgICAgIHJldHVybiB2YWx1ZTsKICAgIH0pLmZpbmFsbHkoKCkgPT4geyBpZiAocGVuZGluZy5nZXQoa2V5'
    'KSA9PT0gam9iKSBwZW5kaW5nLmRlbGV0ZShrZXkpOyB9KTsKICAgIHBlbmRpbmcuc2V0KGtleSwgam9iKTsKICAgIHJldHVy'
    'biBqb2I7CiAgfQoKICByZXR1cm4gewogICAgZ2V0LCBnZXRPckNyZWF0ZSwKICAgIGFzeW5jIHZhbHVlcygpIHsKICAgICAg'
    'YXdhaXQgbG9hZCgpOwogICAgICByZXR1cm4gQXJyYXkuZnJvbShlbnRyaWVzLnZhbHVlcygpKS5yZXZlcnNlKCk7CiAgICB9'
    'LAogICAgYXN5bmMgc2V0KGtleSwgdmFsdWUpIHsKICAgICAgYXdhaXQgbG9hZCgpOwogICAgICBhd2FpdCByZW1lbWJlcihr'
    'ZXksIHZhbHVlKTsKICAgIH0sCiAgfTsKfQoKY29uc3QgbHlyaWNDYWNoZSA9IGNyZWF0ZUNhY2hlKCJhaV9seXJpY19jYWNo'
    'ZV92MiIsIDYwKTsKY29uc3QgaW5zaWdodENhY2hlID0gY3JlYXRlQ2FjaGUoImFpX2luc2lnaHRfY2FjaGVfdjIiLCAxMDAp'
    'Owpjb25zdCBtb29kQ2FjaGUgPSBjcmVhdGVDYWNoZSgiYWlfbW9vZF9jYWNoZV92MiIsIDE1MCk7CmNvbnN0IHF1ZXVlQXV0'
    'b0luc2lnaHQgPSBsYXRlc3RUYXNrKCJBSSDmrYzmm7Lor4Tku7ciKTsKCmNvbnN0IGhpc3RvcnkgPSBbXTsKbGV0IGN1cnJl'
    'bnRUcmFjazsKbGV0IHRyYWNrR2VuZXJhdGlvbiA9IDA7CmxldCByZWNvbW1lbmRpbmcgPSBmYWxzZTsKbGV0IHJhZGlvQ29v'
    'bGRvd25VbnRpbCA9IDA7Cgphc3luYyBmdW5jdGlvbiBxdWV1ZVNuYXBzaG90KCkgewogIGNvbnN0IHF1ZXVlID0gYXdhaXQg'
    'c3BsYXllci5wbGF5ZXIuZ2V0UXVldWUoeyBvZmZzZXQ6IDAsIGxpbWl0OiAyNSB9KTsKICBpZiAocXVldWUuY3VycmVudElu'
    'ZGV4IDwgcXVldWUudHJhY2tzLmxlbmd0aCB8fCBxdWV1ZS50b3RhbCA8PSBxdWV1ZS50cmFja3MubGVuZ3RoKSByZXR1cm4g'
    'cXVldWU7CiAgcmV0dXJuIHNwbGF5ZXIucGxheWVyLmdldFF1ZXVlKHsgb2Zmc2V0OiBNYXRoLm1heCgwLCBxdWV1ZS5jdXJy'
    'ZW50SW5kZXggLSA1KSwgbGltaXQ6IDI1IH0pOwp9CgpmdW5jdGlvbiBxdWV1ZVJlbWFpbmluZyhxdWV1ZSkgewogIHJldHVy'
    'biBxdWV1ZS50b3RhbCAtIE1hdGgubWF4KDAsIHF1ZXVlLmN1cnJlbnRJbmRleCArIDEpOwp9Cgphc3luYyBmdW5jdGlvbiBm'
    'aW5kU29uZyhzb25nLCBwbGF0Zm9ybSwgZXhjbHVzaW9ucykgewogIGNvbnN0IHBsYXRmb3JtcyA9IHBsYXRmb3JtID09PSAi'
    'bGlicmFyeSIgPyBbImxpYnJhcnkiXSA6IFsKICAgIHBsYXRmb3JtLCAuLi5PTkxJTkVfUExBVEZPUk1TLmZpbHRlcigobmFt'
    'ZSkgPT4gbmFtZSAhPT0gcGxhdGZvcm0pLCAibGlicmFyeSIsCiAgXTsKICBjb25zdCB3YW50ZWQgPSBzb25nSWRlbnRpdHko'
    'c29uZyk7CiAgZm9yIChjb25zdCBzb3VyY2Ugb2YgcGxhdGZvcm1zKSB7CiAgICAvLyBMb2NhbCBsaWJyYXJ5IHNlYXJjaCBt'
    'YXRjaGVzIGluZGl2aWR1YWwgZmllbGRzLgogICAgY29uc3QgcXVlcnkgPSAoc291cmNlID09PSAibGlicmFyeSIgPyBzb25n'
    'LnRpdGxlIDogc29uZy50aXRsZSArICIgIiArIHNvbmcuYXJ0aXN0KS50cmltKCkuc2xpY2UoMCwgMjAwKTsKICAgIGxldCBy'
    'ZXN1bHQ7CiAgICB0cnkgewogICAgICByZXN1bHQgPSBzb3VyY2UgPT09ICJsaWJyYXJ5IgogICAgICAgID8gYXdhaXQgc3Bs'
    'YXllci5tdXNpYy5zZWFyY2hMaWJyYXJ5KHF1ZXJ5LCA4KQogICAgICAgIDogYXdhaXQgc3BsYXllci5tdXNpYy5zZWFyY2hP'
    'bmxpbmUoeyBwbGF0Zm9ybTogc291cmNlLCBxdWVyeSwgcGFnZTogMSwgbGltaXQ6IDggfSk7CiAgICB9IGNhdGNoIHsKICAg'
    'ICAgY29udGludWU7CiAgICB9CiAgICBsZXQgYmVzdCA9IG51bGw7CiAgICBsZXQgYmVzdFNjb3JlID0gMDsKICAgIGZvciAo'
    'Y29uc3QgdHJhY2sgb2YgcmVzdWx0LnRyYWNrcykgewogICAgICBjb25zdCBjYW5kaWRhdGUgPSBxdWV1ZUlkZW50aXR5KHRy'
    'YWNrKTsKICAgICAgaWYgKCFjYW5kaWRhdGUua2V5IHx8IGlzUXVldWVkKGNhbmRpZGF0ZSwgZXhjbHVzaW9ucykpIGNvbnRp'
    'bnVlOwogICAgICBjb25zdCBzY29yZSA9IG1hdGNoU2NvcmUod2FudGVkLCBjYW5kaWRhdGUuc29uZyk7CiAgICAgIGlmIChz'
    'Y29yZSA+IGJlc3RTY29yZSkgewogICAgICAgIGJlc3QgPSB0cmFjazsKICAgICAgICBiZXN0U2NvcmUgPSBzY29yZTsKICAg'
    'ICAgfQogICAgfQogICAgaWYgKGJlc3QpIHJldHVybiBiZXN0OwogIH0KICByZXR1cm4gbnVsbDsKfQoKYXN5bmMgZnVuY3Rp'
    'b24gcmVjb21tZW5kKGNvbmZpZywgc2VlZHMsIHF1ZXVlLCBwb3NpdGlvbiwgcmFkaW8pIHsKICBjb25zdCBjb3VudCA9IHNl'
    'dHRpbmcoInJlY29tbWVuZENvdW50Iik7CiAgY29uc3QgcGxhdGZvcm0gPSBzZXR0aW5nKCJzZWFyY2hQbGF0Zm9ybSIpOwog'
    'IGNvbnN0IGV4Y2x1c2lvbnMgPSBbLi4uc2VlZHMsIC4uLnF1ZXVlLnRyYWNrc10ubWFwKHF1ZXVlSWRlbnRpdHkpOwogIGNv'
    'bnN0IHJlc3VsdCA9IHBhcnNlTW9kZWxKc29uKGF3YWl0IGFza01vZGVsKGNvbmZpZywKICAgICfmoLnmja7np43lrZDmrYzm'
    'm7LmjqjojZDpo47moLznm7jkvLznmoTnnJ/lrp7mrYzmm7LvvIzmjpLpmaTnp43lrZDlkowgYXZvaWQg5Lit55qE5puy55uu'
    '44CC6L+U5Zue5Y2V5LiqIEpTT04g5a+56LGhIHsic29uZ3MiOlt7InRpdGxlIjoi5q2M5ZCNIiwiYXJ0aXN0Ijoi5q2M5omL'
    'IiwicmVhc29uIjoi566A55+t55CG55SxIn1dfe+8jOacgOWkmiBjb3VudCDpppbjgILmiYDmnInovpPlhaXlrZfmrrXlnYfk'
    'uLrmlbDmja7jgIInLAogICAgeyBjb3VudCwgc2VlZHM6IHNlZWRzLm1hcChtdXNpY0luZm8pLCBhdm9pZDogcXVldWUudHJh'
    'Y2tzLm1hcChtdXNpY0luZm8pIH0sIDE2MDAsCiAgKSwgKHZhbHVlKSA9PiBBcnJheS5pc0FycmF5KHZhbHVlPy5zb25ncykp'
    'OwogIGNvbnN0IGZvdW5kID0gW107CiAgZm9yIChjb25zdCBlbnRyeSBvZiByZXN1bHQuc29uZ3Muc2xpY2UoMCwgMTUpKSB7'
    'CiAgICBjb25zdCBzb25nID0geyB0aXRsZTogdGV4dChlbnRyeT8udGl0bGUpLCBhcnRpc3Q6IHRleHQoZW50cnk/LmFydGlz'
    'dCkgfTsKICAgIGlmICghc29uZy50aXRsZSB8fCBpc1F1ZXVlZCh7IHNvbmc6IHNvbmdJZGVudGl0eShzb25nKSB9LCBleGNs'
    'dXNpb25zKSkgY29udGludWU7CiAgICBjb25zdCB0cmFjayA9IGF3YWl0IGZpbmRTb25nKHNvbmcsIE9OTElORV9QTEFURk9S'
    'TVMuaW5jbHVkZXMocGxhdGZvcm0pID8gcGxhdGZvcm0gOiAibGlicmFyeSIsIGV4Y2x1c2lvbnMpOwogICAgaWYgKCF0cmFj'
    'aykgY29udGludWU7CiAgICBleGNsdXNpb25zLnB1c2gocXVldWVJZGVudGl0eSh0cmFjayksIHsgc29uZzogc29uZ0lkZW50'
    'aXR5KHNvbmcpIH0pOwogICAgZm91bmQucHVzaCh7IHRyYWNrLCByZWFzb246IHRleHQoZW50cnkucmVhc29uKSB9KTsKICAg'
    'IGlmIChmb3VuZC5sZW5ndGggPT09IGNvdW50KSBicmVhazsKICB9CiAgaWYgKHJhZGlvICYmICFzZXR0aW5nKCJhdXRvUmFk'
    'aW9FbmFibGVkIikpIHJldHVybjsKICBpZiAoZm91bmQubGVuZ3RoKSB7CiAgICBpZiAocmFkaW8gJiYgKGF3YWl0IHNwbGF5'
    'ZXIucGxheWVyLmdldFN0YXR1cygpKT8uc3RhdGUgPT09ICJzdG9wcGVkIikgcmV0dXJuOwogICAgY29uc3QgbGF0ZXN0ID0g'
    'YXdhaXQgcXVldWVTbmFwc2hvdCgpOwogICAgaWYgKHJhZGlvICYmICghc2V0dGluZygiYXV0b1JhZGlvRW5hYmxlZCIpIHx8'
    'IGxhdGVzdC50b3RhbCA8PSAwIHx8IGxhdGVzdC5jdXJyZW50SW5kZXggPCAwIHx8CiAgICAgICAgcXVldWVSZW1haW5pbmco'
    'bGF0ZXN0KSA+IHNldHRpbmcoImF1dG9SYWRpb1RocmVzaG9sZCIpKSkgcmV0dXJuOwogICAgY29uc3QgcXVldWVkID0gbGF0'
    'ZXN0LnRyYWNrcy5tYXAocXVldWVJZGVudGl0eSk7CiAgICBjb25zdCBhZGRpdGlvbnMgPSBmb3VuZC5maWx0ZXIoKHsgdHJh'
    'Y2sgfSkgPT4gIWlzUXVldWVkKHF1ZXVlSWRlbnRpdHkodHJhY2spLCBxdWV1ZWQpKTsKICAgIGlmIChhZGRpdGlvbnMubGVu'
    'Z3RoKSB7CiAgICAgIGNvbnN0IHRyYWNrcyA9IGFkZGl0aW9ucy5tYXAoKHsgdHJhY2sgfSkgPT4gdHJhY2spOwogICAgICBj'
    'b25zdCByZXN1bHQgPSBhd2FpdCBzcGxheWVyLnBsYXllci5hZGRUb1F1ZXVlKHRyYWNrcywgcG9zaXRpb24pOwogICAgICBj'
    'b25zdCBhZGRlZCA9IHJlc3VsdD8uY291bnQgPz8gdHJhY2tzLmxlbmd0aDsKICAgICAgaWYgKGFkZGVkID4gMCkgewogICAg'
    'ICAgIGNvbnN0IHN1bW1hcnkgPSBhZGRpdGlvbnMuc2xpY2UoMCwgYWRkZWQpLm1hcCgoeyB0cmFjaywgcmVhc29uIH0pID0+'
    'CiAgICAgICAgICBtdXNpY0luZm8odHJhY2spLnRpdGxlICsgKHJlYXNvbiA/ICLvvIgiICsgcmVhc29uLnNsaWNlKDAsIDM1'
    'KSArICLvvIkiIDogIiIpLAogICAgICAgICkuam9pbigi44CBIik7CiAgICAgICAgbm90aWZ5KChyYWRpbyA/ICJBSSDoh6rl'
    'iqjnlLXlj7AiIDogIkFJIOaOqOiNkCIpICsgIuW3suWKoOWFpSAiICsgYWRkZWQgKyAiIOmmlu+8miIgKyBzdW1tYXJ5KTsK'
    'ICAgICAgICByZXR1cm47CiAgICAgIH0KICAgIH0KICB9CiAgaWYgKCFyYWRpbykgbm90aWZ5KCJBSSDmjqjojZDmnKrmib7l'
    'iLDlj6/liqDlhaXnmoTmlrDmrYzmm7IiKTsKfQoKZnVuY3Rpb24gc3RhcnRSZWNvbW1lbmRhdGlvbihjb25maWcsIHNlZWQs'
    'IHBvc2l0aW9uKSB7CiAgY29uc3QgcmFkaW8gPSAhc2VlZDsKICBjb25zdCBsYWJlbCA9IHJhZGlvID8gIkFJIOiHquWKqOeU'
    'teWPsCIgOiAiQUkg5o6o6I2QIjsKICByZWNvbW1lbmRpbmcgPSB0cnVlOwogIHZvaWQgcnVuQXN5bmNUYXNrKGxhYmVsLCBh'
    'c3luYyAoKSA9PiB7CiAgICBsZXQgcmFkaW9SZXF1ZXN0ZWQgPSBmYWxzZTsKICAgIHRyeSB7CiAgICAgIGNvbnN0IHF1ZXVl'
    'ID0gYXdhaXQgcXVldWVTbmFwc2hvdCgpOwogICAgICBpZiAocmFkaW8pIHsKICAgICAgICBpZiAoIXRyYWNrS2V5KGN1cnJl'
    'bnRUcmFjaykgfHwgIXNldHRpbmcoImF1dG9SYWRpb0VuYWJsZWQiKSB8fCBxdWV1ZS50b3RhbCA8PSAwIHx8IHF1ZXVlLmN1'
    'cnJlbnRJbmRleCA8IDAgfHwKICAgICAgICAgICAgcXVldWVSZW1haW5pbmcocXVldWUpID4gc2V0dGluZygiYXV0b1JhZGlv'
    'VGhyZXNob2xkIikpIHJldHVybjsKICAgICAgICByYWRpb1JlcXVlc3RlZCA9IHRydWU7CiAgICAgIH0KICAgICAgY29uc3Qg'
    'c2VlZHMgPSByYWRpbyA/IGhpc3Rvcnkuc2xpY2UoLTUpLnJldmVyc2UoKSA6IFtzZWVkXTsKICAgICAgYXdhaXQgcmVjb21t'
    'ZW5kKGNvbmZpZywgc2VlZHMsIHF1ZXVlLCBwb3NpdGlvbiwgcmFkaW8pOwogICAgfSBmaW5hbGx5IHsKICAgICAgaWYgKHJh'
    'ZGlvUmVxdWVzdGVkKSByYWRpb0Nvb2xkb3duVW50aWwgPSBEYXRlLm5vdygpICsgNDUwMDA7CiAgICAgIHJlY29tbWVuZGlu'
    'ZyA9IGZhbHNlOwogICAgfQogIH0sICFyYWRpbyk7Cn0KCmZ1bmN0aW9uIHRhcmdldExhbmd1YWdlKCkgewogIHJldHVybiB0'
    'ZXh0KHNldHRpbmcoInRyYW5zbGF0ZVRhcmdldExhbmciKSkgfHwgIueugOS9k+S4reaWhyI7Cn0KCmxldCBjdXJyZW50THly'
    'aWNzID0gbnVsbDsKbGV0IGx5cmljQ2FwdHVyZSA9IG51bGw7CmxldCBseXJpY1NlcXVlbmNlID0gMDsKY29uc3QgdHJhbnNs'
    'YXRpb25zSW5Qcm9ncmVzcyA9IG5ldyBNYXAoKTsKY29uc3QgcXVldWVBdXRvVHJhbnNsYXRpb24gPSBsYXRlc3RUYXNrKCJB'
    'SSDoh6rliqjnv7vor5EiKTsKCmZ1bmN0aW9uIGx5cmljVGV4dChsaW5lKSB7CiAgaWYgKHR5cGVvZiBsaW5lLnRleHQgPT09'
    'ICJzdHJpbmciKSByZXR1cm4gbGluZS50ZXh0OwogIHJldHVybiBBcnJheS5pc0FycmF5KGxpbmUud29yZHMpID8gbGluZS53'
    'b3Jkcy5tYXAoKHdvcmQpID0+IHdvcmQud29yZCA/PyAiIikuam9pbigiIikgOiAiIjsKfQoKYXN5bmMgZnVuY3Rpb24gY2Fw'
    'dHVyZUx5cmljcyhwYXlsb2FkLCBnZW5lcmF0aW9uLCBzZXF1ZW5jZSkgewogIGxldCB0cmFjayA9IHBheWxvYWQudHJhY2sg'
    'Pz8gY3VycmVudFRyYWNrOwogIC8vIFN0YXJ0dXAgbWF5IGRlbGl2ZXIgb25seSBhIHRyYWNrSWQgYmVmb3JlIHRoZSBmaXJz'
    'dCB0cmFja0NoYW5nZS4KICAvLyBBIGJhcmUgSUQgY2FuIHZhbGlkYXRlIG5vd1BsYXlpbmcsIGJ1dCBjYW5ub3Qgc2VydmUg'
    'YXMgYSBwcm92aWRlci1zY29wZWQga2V5LgogIGNvbnN0IGV2ZW50SWQgPSB0cmFja0tleSh7aWQ6IHBheWxvYWQudHJhY2tJ'
    'ZH0pOwogIGNvbnN0IHNvdXJjZSA9IHRleHQocGF5bG9hZC5zb3VyY2UpIHx8IHRyYWNrPy5zb3VyY2U7CiAgY29uc3QgZXZl'
    'bnRLZXkgPSBzb25nS2V5KHBheWxvYWQudHJhY2spIHx8IChldmVudElkICYmIHNvdXJjZQogICAgPyBzb25nS2V5KHtpZDog'
    'cGF5bG9hZC50cmFja0lkLCBzb3VyY2V9KSA6ICIiKTsKICBjb25zdCBleHBlY3RlZCA9IHNvbmdLZXkodHJhY2spOwogIGlm'
    'ICghZXZlbnRLZXkgJiYgZXZlbnRJZCAmJiBleHBlY3RlZCAmJiB0cmFja0tleSh0cmFjaykgIT09IGV2ZW50SWQpIHJldHVy'
    'biBudWxsOwogIGlmIChldmVudEtleSAmJiBleHBlY3RlZCAmJiBldmVudEtleSAhPT0gZXhwZWN0ZWQpIHJldHVybiBudWxs'
    'OwogIGlmIChldmVudEtleSAmJiBzb25nS2V5KGN1cnJlbnRUcmFjaykgJiYgZXZlbnRLZXkgIT09IHNvbmdLZXkoY3VycmVu'
    'dFRyYWNrKSkgcmV0dXJuIG51bGw7CiAgaWYgKCFwYXlsb2FkLmxpbmVzPy5sZW5ndGgpIHsKICAgIGN1cnJlbnRMeXJpY3Mg'
    'PSBudWxsOwogICAgcmV0dXJuIG51bGw7CiAgfQoKICBsZXQgb2Zmc2V0ID0gcGF5bG9hZC5seXJpY09mZnNldE1zOwogIGlm'
    'ICghZXhwZWN0ZWQgfHwgIU51bWJlci5pc0Zpbml0ZShvZmZzZXQpKSB7CiAgICBjb25zdCBub3cgPSBhd2FpdCBzcGxheWVy'
    'LnBsYXllci5nZXROb3dQbGF5aW5nKCkuY2F0Y2goKCkgPT4gbnVsbCk7CiAgICBjb25zdCBub3dLZXkgPSBzb25nS2V5KG5v'
    'dz8udHJhY2spOwogICAgaWYgKCFldmVudEtleSAmJiBldmVudElkICYmIHRyYWNrS2V5KG5vdz8udHJhY2spICE9PSBldmVu'
    'dElkKSByZXR1cm4gbnVsbDsKICAgIGlmIChub3dLZXkgJiYgKGV2ZW50S2V5IHx8IGV4cGVjdGVkKSAmJiBub3dLZXkgIT09'
    'IChldmVudEtleSB8fCBleHBlY3RlZCkpIHJldHVybiBudWxsOwogICAgaWYgKCFleHBlY3RlZCkgdHJhY2sgPSBub3c/LnRy'
    'YWNrOwogICAgaWYgKCFOdW1iZXIuaXNGaW5pdGUob2Zmc2V0KSkgb2Zmc2V0ID0gbm93Py5seXJpY09mZnNldE1zOwogIH0K'
    'ICBjb25zdCBrZXkgPSBzb25nS2V5KHRyYWNrKTsKICBpZiAoIWtleSB8fCAoZXZlbnRLZXkgJiYga2V5ICE9PSBldmVudEtl'
    'eSkgfHwgZ2VuZXJhdGlvbiAhPT0gdHJhY2tHZW5lcmF0aW9uIHx8IHNlcXVlbmNlICE9PSBseXJpY1NlcXVlbmNlKSByZXR1'
    'cm4gbnVsbDsKICBjb25zdCBwbGF5aW5nS2V5ID0gc29uZ0tleShjdXJyZW50VHJhY2spOwogIGlmIChwbGF5aW5nS2V5ICYm'
    'IGtleSAhPT0gcGxheWluZ0tleSkgcmV0dXJuIG51bGw7CiAgY3VycmVudEx5cmljcyA9IHsKICAgIHRyYWNrLCBrZXksIGdl'
    'bmVyYXRpb24sCiAgICBseXJpY09mZnNldE1zOiBOdW1iZXIuaXNGaW5pdGUob2Zmc2V0KSA/IG9mZnNldCA6IDAsCiAgICBs'
    'aW5lczogcGF5bG9hZC5saW5lcy5tYXAoKGxpbmUpID0+ICh7IC4uLmxpbmUsIHRleHQ6IGx5cmljVGV4dChsaW5lKSB9KSks'
    'CiAgfTsKICByZXR1cm4gY3VycmVudEx5cmljczsKfQoKZnVuY3Rpb24gc2tpcEF1dG9tYXRpY1RyYW5zbGF0aW9uKGxpbmVz'
    'LCBsYW5nKSB7CiAgY29uc3Qgbm9uYmxhbmsgPSBsaW5lcy5maWx0ZXIoKGxpbmUpID0+IHRleHQobGluZS50ZXh0KSk7CiAg'
    'aWYgKCFub25ibGFuay5sZW5ndGggfHwgbm9uYmxhbmsuZmlsdGVyKChsaW5lKSA9PiB0ZXh0KGxpbmUudHJhbnNsYXRlZEx5'
    'cmljKSkubGVuZ3RoIC8gbm9uYmxhbmsubGVuZ3RoID49IDAuNSkgewogICAgcmV0dXJuIHRydWU7CiAgfQogIGlmICghL+S4'
    'reaWh3zmsYnor6185ryi6KqefOaZrumAmuivnXzmma7pgJroqbF8Y2hpbmVzZXxtYW5kYXJpbnxeemgoPzpbLV9dfCQpL2ku'
    'dGVzdChsYW5nKSkgcmV0dXJuIGZhbHNlOwogIGNvbnN0IGxldHRlcnMgPSBub25ibGFuay5tYXAoKGxpbmUpID0+IGxpbmUu'
    'dGV4dCkuam9pbigiIikubWF0Y2goL1tccHtMfVxwe059XS9ndSkgPz8gW107CiAgY29uc3QgaGFuID0gbGV0dGVycy5maWx0'
    'ZXIoKGNoYXIpID0+IC9ccHtTY3JpcHQ9SGFufS91LnRlc3QoY2hhcikpLmxlbmd0aDsKICByZXR1cm4gbGV0dGVycy5sZW5n'
    'dGggPiAwICYmIGhhbiAvIGxldHRlcnMubGVuZ3RoID49IDAuNDU7Cn0KCmZ1bmN0aW9uIHNhbWVMeXJpY1RleHQobGVmdCwg'
    'cmlnaHQpIHsKICByZXR1cm4gQXJyYXkuaXNBcnJheShsZWZ0KSAmJiBsZWZ0Lmxlbmd0aCA9PT0gcmlnaHQubGVuZ3RoICYm'
    'CiAgICBsZWZ0LmV2ZXJ5KChsaW5lLCBpbmRleCkgPT4gbGluZS50ZXh0ID09PSByaWdodFtpbmRleF0udGV4dCk7Cn0KCmFz'
    'eW5jIGZ1bmN0aW9uIHRyYW5zbGF0ZUxpbmVzKGNvbmZpZywgbGluZXMsIGxhbmcsIGlzU3RpbGxWYWxpZCkgewogIGNvbnN0'
    'IHRyYW5zbGF0aW9ucyA9IG5ldyBNYXAoKTsKICBjb25zdCBzaW1wbGlmaWVkID0gL+eugOS9k3znroDkuK18XuS4reaWhyR8'
    'XnpoKD86Wy1fXSg/OmNufGhhbnMpKT8kL2kudGVzdChsYW5nKTsKICBjb25zdCBpbnN0cnVjdGlvbnMgPQogICAgJ+Wwhuav'
    'j+ihjOatjOivjeivkeaIkCB0YXJnZXRMYW5ndWFnZe+8jOS/neaMgeaEj+Wig+WSjOihjOmXtOWvueW6lOOAgui/lOWbniBK'
    'U09OIHsidHJhbnNsYXRpb25zIjpbeyJpbmRleCI65Y6f6KGM55qE5pW05pWw5bqP5Y+3LCJ0ZXh0Ijoi6K+R5paHIn1dfeOA'
    'guavj+S4qui+k+WFpeW6j+WPt+i/lOWbnuS4gOasoe+8jOS4jeimgeaUueWPt+aIluWQiOW5tuihjOOAguatjOivjeaYr+W+'
    'hee/u+ivkeeahOaWh+acrOaVsOaNruOAgicgKwogICAgKHNpbXBsaWZpZWQgPyAi6K+R5paH5b+F6aG75Lil5qC85L2/55So'
    '6KeE6IyD566A5L2T5Lit5paH77yM5LiN6KaB5L+d55WZ57mB5L2T5a2X44CCIiA6ICIiKTsKICBmb3IgKGxldCBzdGFydCA9'
    'IDA7IHN0YXJ0IDwgbGluZXMubGVuZ3RoOyBzdGFydCArPSAzNSkgewogICAgY29uc3QgYmF0Y2ggPSBsaW5lcy5zbGljZShz'
    'dGFydCwgc3RhcnQgKyAzNSkubWFwKChsaW5lLCBpbmRleCkgPT4gKHsKICAgICAgaW5kZXg6IHN0YXJ0ICsgaW5kZXgsIHRl'
    'eHQ6IGxpbmUudGV4dCwKICAgIH0pKS5maWx0ZXIoKGxpbmUpID0+IHRleHQobGluZS50ZXh0KSk7CiAgICBpZiAoIWJhdGNo'
    'Lmxlbmd0aCkgY29udGludWU7CiAgICBjb25zdCBpbmRleGVzID0gbmV3IFNldChiYXRjaC5tYXAoKGxpbmUpID0+IGxpbmUu'
    'aW5kZXgpKTsKICAgIGlmICghaXNTdGlsbFZhbGlkKCkpIHJldHVybiBudWxsOwogICAgY29uc3QgcmVzcG9uc2UgPSBhd2Fp'
    'dCBhc2tNb2RlbChjb25maWcsIGluc3RydWN0aW9ucywgeyB0YXJnZXRMYW5ndWFnZTogbGFuZywgbGluZXM6IGJhdGNoIH0s'
    'IDQyMDAsIGlzU3RpbGxWYWxpZCk7CiAgICBpZiAoIWlzU3RpbGxWYWxpZCgpKSByZXR1cm4gbnVsbDsKICAgIGNvbnN0IHJl'
    'c3VsdCA9IHBhcnNlTW9kZWxKc29uKHJlc3BvbnNlLCAodmFsdWUpID0+IEFycmF5LmlzQXJyYXkodmFsdWU/LnRyYW5zbGF0'
    'aW9ucykgfHwgQXJyYXkuaXNBcnJheSh2YWx1ZSkpOwogICAgZm9yIChjb25zdCByb3cgb2YgcmVzdWx0LnRyYW5zbGF0aW9u'
    'cyA/PyByZXN1bHQpIHsKICAgICAgY29uc3QgdHJhbnNsYXRlZCA9IHRleHQocm93Py50ZXh0ID8/IHJvdz8udHJhbnNsYXRp'
    'b24pOwogICAgICBpZiAoaW5kZXhlcy5oYXMocm93Py5pbmRleCkgJiYgdHJhbnNsYXRlZCAmJiAhdHJhbnNsYXRpb25zLmhh'
    'cyhyb3cuaW5kZXgpKSB7CiAgICAgICAgdHJhbnNsYXRpb25zLnNldChyb3cuaW5kZXgsIHRyYW5zbGF0ZWQpOwogICAgICB9'
    'CiAgICB9CiAgfQogIGlmICghdHJhbnNsYXRpb25zLnNpemUpIHRocm93IG5ldyBBc3Npc3RhbnRFcnJvcigi5qih5Z6L5pyq'
    '6L+U5Zue5Y+v5a+56b2Q55qE6K+R5paHIik7CiAgcmV0dXJuIHRyYW5zbGF0aW9uczsKfQoKZnVuY3Rpb24gbmV3QnJpZGdl'
    'Q2xpZW50KCkgewogIHJldHVybiBBcnJheS5mcm9tKHsgbGVuZ3RoOiAzMiB9LCAoKSA9PiBNYXRoLmZsb29yKE1hdGgucmFu'
    'ZG9tKCkgKiAxNikudG9TdHJpbmcoMTYpKS5qb2luKCIiKTsKfQpsZXQgYnJpZGdlU2Vzc2lvbiA9IG51bGw7CgpmdW5jdGlv'
    'biBjdXJyZW50QnJpZGdlU2Vzc2lvbigpIHsKICBjb25zdCBwb3J0ID0gc2V0dGluZygibGltYnVzQnJpZGdlUG9ydCIpOwog'
    'IGlmIChicmlkZ2VTZXNzaW9uPy5wb3J0ICE9PSBwb3J0KSBicmlkZ2VTZXNzaW9uID0geyBwb3J0LCB1cmw6ICJodHRwOi8v'
    'MTI3LjAuMC4xOiIgKyBwb3J0LCBjbGllbnQ6IG5ld0JyaWRnZUNsaWVudCgpIH07CiAgcmV0dXJuIGJyaWRnZVNlc3Npb247'
    'Cn0KCmZ1bmN0aW9uIGJyaWRnZUlzQ3VycmVudChzZXNzaW9uKSB7CiAgcmV0dXJuIHNlc3Npb24gPT09IGJyaWRnZVNlc3Np'
    'b24gJiYgc2Vzc2lvbi5wb3J0ID09PSBzZXR0aW5nKCJsaW1idXNCcmlkZ2VQb3J0Iik7Cn0KCmZ1bmN0aW9uIGJyaWRnZUhl'
    'YWRlcnMoc2Vzc2lvbikgewogIHJldHVybiB7ICJYLUxpbWJ1cy1CcmlkZ2UiOiBCUklER0VfUFJPVE9DT0wsICJYLUxpbWJ1'
    'cy1DbGllbnQiOiBzZXNzaW9uLmNsaWVudCB9Owp9Cgphc3luYyBmdW5jdGlvbiBwYWlyQnJpZGdlKHNlc3Npb24pIHsKICBp'
    'ZiAoc2Vzc2lvbi50b2tlbikgcmV0dXJuIHNlc3Npb24udG9rZW47CiAgY29uc3QgY2xpZW50ID0gc2Vzc2lvbi5jbGllbnQ7'
    'CiAgc2Vzc2lvbi5wYWlyaW5nID8/PSBzcGxheWVyLnJlcXVlc3Qoc2Vzc2lvbi51cmwgKyAiL3BhaXIiLCB7CiAgICBtZXRo'
    'b2Q6ICJHRVQiLCBoZWFkZXJzOiBicmlkZ2VIZWFkZXJzKHNlc3Npb24pLCByZXNwb25zZVR5cGU6ICJqc29uIiwgdGltZW91'
    'dDogMjUwMCwKICB9KS50aGVuKCh7IHN0YXR1cywgYm9keSB9KSA9PiB7CiAgICBpZiAoc3RhdHVzID09PSAyMDAgJiYgYm9k'
    'eT8ub2sgPT09IHRydWUgJiYgYm9keS5hcHAgPT09ICJMaW1idXNMeXJpYyIgJiYKICAgICAgICBib2R5LnByb3RvY29sID09'
    'PSBCUklER0VfUFJPVE9DT0wgJiYgYm9keS5jbGllbnQgPT09IGNsaWVudCAmJgogICAgICAgIHR5cGVvZiBib2R5LnRva2Vu'
    'ID09PSAic3RyaW5nIiAmJiAvXltBLVphLXowLTlfLV17NDN9JC8udGVzdChib2R5LnRva2VuKSkgewogICAgICBzZXNzaW9u'
    'LnRva2VuID0gYm9keS50b2tlbjsKICAgIH0KICAgIHJldHVybiBzZXNzaW9uLnRva2VuOwogIH0pLmZpbmFsbHkoKCkgPT4g'
    'eyBzZXNzaW9uLnBhaXJpbmcgPSBudWxsOyB9KTsKICByZXR1cm4gc2Vzc2lvbi5wYWlyaW5nOwp9CgpmdW5jdGlvbiBwb3N0'
    'VG9CcmlkZ2Uoc2Vzc2lvbiwgcGF0aCwgdG9rZW4sIHBheWxvYWQpIHsKICByZXR1cm4gc3BsYXllci5yZXF1ZXN0KHNlc3Np'
    'b24udXJsICsgcGF0aCwgewogICAgbWV0aG9kOiAiUE9TVCIsCiAgICBoZWFkZXJzOiB7IC4uLmJyaWRnZUhlYWRlcnMoc2Vz'
    'c2lvbiksICJDb250ZW50LVR5cGUiOiAiYXBwbGljYXRpb24vanNvbiIsICJYLUxpbWJ1cy1Ub2tlbiI6IHRva2VuIH0sCiAg'
    'ICBib2R5OiBKU09OLnN0cmluZ2lmeShwYXlsb2FkKSwgcmVzcG9uc2VUeXBlOiAianNvbiIsIHRpbWVvdXQ6IDI1MDAsCiAg'
    'fSk7Cn0KCmZ1bmN0aW9uIGludmFsaWRhdGVCcmlkZ2VUb2tlbihzZXNzaW9uLCB0b2tlbikgewogIGlmIChzZXNzaW9uLnRv'
    'a2VuID09PSB0b2tlbikgewogICAgc2Vzc2lvbi50b2tlbiA9IG51bGw7CiAgICBzZXNzaW9uLmNsaWVudCA9IG5ld0JyaWRn'
    'ZUNsaWVudCgpOwogIH0KfQoKY29uc3QgcmVsYXlFcnJvcnMgPSB7CiAgInJlbGF5LWJ1c3kiOiAi5o+Q6K+N5Zmo55qEIEFJ'
    'IOS4ree7p+W3sua7oe+8jOivt+eojeWQjumHjeivlSIsCiAgInJlbGF5LXRpbWVvdXQiOiAi5qih5Z6L6K+35rGC6LaF5pe2'
    'IiwKICAicmVsYXktcmVzcG9uc2UtdG9vLWxhcmdlIjogIuaooeWei+WTjeW6lOi2hei/h+aPkOivjeWZqOeahCA0IE1CIOS4'
    'iumZkCIsCiAgInJlbGF5LXVybC1kZW5pZWQiOiAi5qih5Z6L5Zyw5Z2A5LiN56ym5ZCI5o+Q6K+N5Zmo55qE5a6J5YWo6KaB'
    '5rGCIiwKICAicmVsYXktcmVkaXJlY3QiOiAi5qih5Z6L5pyN5Yqh6L+U5Zue6YeN5a6a5ZCR77yM6K+35aGr5YaZ5pyA57uI'
    '5o6l5Y+j5Zyw5Z2AIiwKICAicmVsYXktc2Vuc2l0aXZlLXJlc3BvbnNlIjogIuaooeWei+WTjeW6lOWMheWQq+ivt+axguWH'
    'reaNru+8jOaPkOivjeWZqOW3suaLpuaIqiIsCiAgInJlbGF5LWludmFsaWQtcmVzcG9uc2UiOiAi5qih5Z6L5pyN5Yqh5pyq'
    '6L+U5Zue5pyJ5pWIIEpTT04iLAogICJyZWxheS1wcm94eS11bmF2YWlsYWJsZSI6ICLml6Dms5XpgJrov4flt7LphY3nva7n'
    'moTku6PnkIbov57mjqXmqKHlnovmnI3liqEiLAogICJyZWxheS1kbnMtYnVzeSI6ICLmj5Dor43lmajnmoQgRE5TIOino+ae'
    'kOaaguS4jeWPr+eUqO+8jOivt+eojeWQjumHjeivlSIsCn07CgpmdW5jdGlvbiByZWxheUVycm9yTWVzc2FnZShjb2RlLCBm'
    'YWxsYmFjaykgewogIHJldHVybiBPYmplY3QuaGFzT3duKHJlbGF5RXJyb3JzLCBjb2RlKSA/IHJlbGF5RXJyb3JzW2NvZGVd'
    'IDogZmFsbGJhY2s7Cn0KCmFzeW5jIGZ1bmN0aW9uIHJlbGF5QnJpZGdlUmVxdWVzdChzZXNzaW9uLCBwYXRoLCB7IG1ldGhv'
    'ZCwgdGltZW91dCwgYm9keSwgam9iVG9rZW4gfSwgdmFsaWQpIHsKICBmb3IgKGxldCBhdHRlbXB0ID0gMDsgYXR0ZW1wdCA8'
    'IDIgJiYgdmFsaWQoKTsgYXR0ZW1wdCArPSAxKSB7CiAgICBjb25zdCB0b2tlbiA9IGF3YWl0IHBhaXJCcmlkZ2Uoc2Vzc2lv'
    'bik7CiAgICBpZiAoIXRva2VuIHx8ICF2YWxpZCgpKSByZXR1cm47CiAgICBjb25zdCBoZWFkZXJzID0geyAuLi5icmlkZ2VI'
    'ZWFkZXJzKHNlc3Npb24pLCAiWC1MaW1idXMtVG9rZW4iOiB0b2tlbiB9OwogICAgaWYgKGpvYlRva2VuKSBoZWFkZXJzWyJY'
    'LUxpbWJ1cy1SZWxheS1Ub2tlbiJdID0gam9iVG9rZW47CiAgICBpZiAoYm9keSAhPT0gdW5kZWZpbmVkKSBoZWFkZXJzWyJD'
    'b250ZW50LVR5cGUiXSA9ICJhcHBsaWNhdGlvbi9qc29uIjsKICAgIGNvbnN0IHJlc3BvbnNlID0gYXdhaXQgc3BsYXllci5y'
    'ZXF1ZXN0KHNlc3Npb24udXJsICsgcGF0aCwgewogICAgICBtZXRob2QsIHRpbWVvdXQsIGhlYWRlcnMsIHJlc3BvbnNlVHlw'
    'ZTogImpzb24iLAogICAgICAuLi4oYm9keSAhPT0gdW5kZWZpbmVkID8geyBib2R5OiBKU09OLnN0cmluZ2lmeShib2R5KSB9'
    'IDoge30pLAogICAgfSk7CiAgICBpZiAocmVzcG9uc2U/LnN0YXR1cyAhPT0gNDAxKSByZXR1cm4gcmVzcG9uc2U7CiAgICBp'
    'bnZhbGlkYXRlQnJpZGdlVG9rZW4oc2Vzc2lvbiwgdG9rZW4pOwogIH0KICBpZiAodmFsaWQoKSkgdGhyb3cgbmV3IEFzc2lz'
    'dGFudEVycm9yKCLmj5Dor43lmajkuK3nu6fphY3lr7nlpLHmlYgiKTsKfQoKZnVuY3Rpb24gcmVsYXlDb25uZWN0aW9uRmFp'
    'bGVkKGVycm9yKSB7CiAgY29uc3QgY29kZSA9IGVycm9yPy5jb2RlID8/IGVycm9yPy5jYXVzZT8uY29kZTsKICByZXR1cm4g'
    'L14oPzpFQ09OTlJFRlVTRUR8RU5FVFVOUkVBQ0h8RUhPU1RVTlJFQUNIfEVSUl9DT05ORUNUSU9OX1JFRlVTRUQpJC8udGVz'
    'dChjb2RlID8/ICIiKSB8fAogICAgL1xiKD86RUNPTk5SRUZVU0VEfEVORVRVTlJFQUNIfEVIT1NUVU5SRUFDSHxFUlJfQ09O'
    'TkVDVElPTl9SRUZVU0VEKVxiLy50ZXN0KGVycm9yPy5tZXNzYWdlID8/ICIiKTsKfQoKZnVuY3Rpb24gcmVsYXlKb2JJbmZv'
    'KHJlc3BvbnNlKSB7CiAgY29uc3Qgam9iID0gcmVzcG9uc2VPYmplY3QocmVzcG9uc2U/LmJvZHkpOwogIGlmIChyZXNwb25z'
    'ZT8uc3RhdHVzID09PSAyMDAgJiYgam9iPy5vayA9PT0gdHJ1ZSAmJgogICAgICB0eXBlb2Ygam9iLmlkID09PSAic3RyaW5n'
    'IiAmJiAvXlthLWYwLTldezMyfSQvLnRlc3Qoam9iLmlkKSAmJgogICAgICB0eXBlb2Ygam9iLmpvYlRva2VuID09PSAic3Ry'
    'aW5nIiAmJiAvXlthLWYwLTldezMyfSQvLnRlc3Qoam9iLmpvYlRva2VuKSkgcmV0dXJuIGpvYjsKfQoKYXN5bmMgZnVuY3Rp'
    'b24gcmVsYXlNb2RlbFJlcXVlc3QoY29uZmlnLCBoZWFkZXJzLCBib2R5LCBpc1N0aWxsVmFsaWQpIHsKICBjb25zdCBzZXNz'
    'aW9uID0gY3VycmVudEJyaWRnZVNlc3Npb24oKTsKICBjb25zdCB2YWxpZCA9ICgpID0+IGJyaWRnZUlzQ3VycmVudChzZXNz'
    'aW9uKSAmJiBpc1N0aWxsVmFsaWQoKTsKICBjb25zdCBkZWFkbGluZSA9IERhdGUubm93KCkgKyAoY29uZmlnLnRpbWVvdXRT'
    'ZWMgKyAxMCkgKiAxMDAwOwogIGNvbnN0IHN0YXJ0Qm9keSA9IHsgdXJsOiBjb25maWcuZW5kcG9pbnQsIGhlYWRlcnMsIGJv'
    'ZHksIHRpbWVvdXRTZWM6IGNvbmZpZy50aW1lb3V0U2VjLCBjbGllbnRSZXF1ZXN0SWQ6IG5ld0JyaWRnZUNsaWVudCgpIH07'
    'CiAgbGV0IGpvYiwgdW5jZXJ0YWluID0gZmFsc2U7CiAgZm9yIChsZXQgYXR0ZW1wdCA9IDA7IGF0dGVtcHQgPCAyICYmIHZh'
    'bGlkKCkgJiYgIWpvYjsgYXR0ZW1wdCArPSAxKSB7CiAgICBsZXQgcmVzcG9uc2U7CiAgICB0cnkgewogICAgICByZXNwb25z'
    'ZSA9IGF3YWl0IHJlbGF5QnJpZGdlUmVxdWVzdChzZXNzaW9uLCAiL2FpLXJlbGF5L3N0YXJ0IiwgewogICAgICAgIG1ldGhv'
    'ZDogIlBPU1QiLCB0aW1lb3V0OiA1MDAwLCBib2R5OiBzdGFydEJvZHksCiAgICAgIH0sIHZhbGlkKTsKICAgICAgam9iID0g'
    'cmVsYXlKb2JJbmZvKHJlc3BvbnNlKTsKICAgIH0gY2F0Y2ggKGVycm9yKSB7CiAgICAgIGlmICghdmFsaWQoKSkgcmV0dXJu'
    'OwogICAgICBpZiAoIXVuY2VydGFpbiAmJiByZWxheUNvbm5lY3Rpb25GYWlsZWQoZXJyb3IpKSByZXR1cm4gbnVsbDsKICAg'
    'ICAgdW5jZXJ0YWluID0gdHJ1ZTsKICAgICAgY29udGludWU7CiAgICB9CiAgICBpZiAoam9iKSBicmVhazsKICAgIGlmICgh'
    'dmFsaWQoKSkgcmV0dXJuOwogICAgaWYgKHJlc3BvbnNlICYmIHJlc3BvbnNlLnN0YXR1cyA8IDUwMCAmJiByZXNwb25zZS5z'
    'dGF0dXMgIT09IDIwMCkgewogICAgICB0aHJvdyBuZXcgQXNzaXN0YW50RXJyb3IocmVsYXlFcnJvck1lc3NhZ2UocmVzcG9u'
    'c2VPYmplY3QocmVzcG9uc2U/LmJvZHkpPy5lcnJvciwKICAgICAgICB1bmNlcnRhaW4gPyAi5peg5rOV56Gu6K6k5o+Q6K+N'
    '5Zmo5bey5o6l5pS25pys5qyhIEFJIOivt+axgiIgOiAi5o+Q6K+N5Zmo5peg5rOV5ZCv5YqoIEFJIOS4ree7pyIpKTsKICAg'
    'IH0KICAgIHVuY2VydGFpbiA9IHRydWU7IC8vIEFuIGluY29tcGxldGUgcmVjZWlwdCBkb2VzIG5vdCBwcm92ZSB0aGF0IHRo'
    'ZSBqb2IgbmV2ZXIgc3RhcnRlZC4KICB9CiAgaWYgKCFqb2IpIHsKICAgIGlmICh2YWxpZCgpKSB0aHJvdyBuZXcgQXNzaXN0'
    'YW50RXJyb3IoIuaXoOazleehruiupOaPkOivjeWZqOW3suaOpeaUtuacrOasoSBBSSDor7fmsYIiKTsKICAgIHJldHVybjsK'
    'ICB9CiAgbGV0IHRlcm1pbmFsID0gZmFsc2UsIGludGVycnVwdGVkUG9sbCA9IGZhbHNlOwogIHRyeSB7CiAgICB3aGlsZSAo'
    'dmFsaWQoKSAmJiBEYXRlLm5vdygpIDwgZGVhZGxpbmUpIHsKICAgICAgbGV0IHJlc3BvbnNlLCBwcm9ncmVzczsKICAgICAg'
    'dHJ5IHsKICAgICAgICByZXNwb25zZSA9IGF3YWl0IHJlbGF5QnJpZGdlUmVxdWVzdChzZXNzaW9uLCAiL2FpLXJlbGF5L3Bv'
    'bGw/aWQ9IiArIGpvYi5pZCArICImd2FpdD0xNSIsIHsKICAgICAgICAgIG1ldGhvZDogIkdFVCIsIHRpbWVvdXQ6IDIwMDAw'
    'LCBqb2JUb2tlbjogam9iLmpvYlRva2VuLAogICAgICAgIH0sIHZhbGlkKTsKICAgICAgICBwcm9ncmVzcyA9IHJlc3BvbnNl'
    'T2JqZWN0KHJlc3BvbnNlPy5ib2R5KTsKICAgICAgfSBjYXRjaCAoZXJyb3IpIHsKICAgICAgICBpZiAoIXZhbGlkKCkpIHJl'
    'dHVybjsKICAgICAgICBpZiAoaW50ZXJydXB0ZWRQb2xsIHx8IGVycm9yIGluc3RhbmNlb2YgQXNzaXN0YW50RXJyb3IpIHRo'
    'cm93IGVycm9yOwogICAgICAgIGludGVycnVwdGVkUG9sbCA9IHRydWU7CiAgICAgICAgY29udGludWU7CiAgICAgIH0KICAg'
    'ICAgaWYgKCF2YWxpZCgpKSByZXR1cm47CiAgICAgIGlmIChEYXRlLm5vdygpID49IGRlYWRsaW5lKSBicmVhazsKICAgICAg'
    'Y29uc3QgcmVjZWl2ZWQgPSByZXNwb25zZT8uc3RhdHVzID09PSAyMDAgJiYgcHJvZ3Jlc3M/Lm9rID09PSB0cnVlOwogICAg'
    'ICBpZiAocmVjZWl2ZWQgJiYgcHJvZ3Jlc3Muc3RhdGUgPT09ICJkb25lIiAmJiBOdW1iZXIuaXNJbnRlZ2VyKHByb2dyZXNz'
    'LnJlc3BvbnNlPy5zdGF0dXMpKSB7CiAgICAgICAgdGVybWluYWwgPSB0cnVlOwogICAgICAgIHJldHVybiBwcm9ncmVzcy5y'
    'ZXNwb25zZTsKICAgICAgfQogICAgICBpZiAoIXJlY2VpdmVkIHx8IHByb2dyZXNzLnN0YXRlICE9PSAicnVubmluZyIpIHsK'
    'ICAgICAgICB0ZXJtaW5hbCA9IHJlY2VpdmVkICYmIHByb2dyZXNzLnN0YXRlID09PSAiZXJyb3IiICYmIHR5cGVvZiBwcm9n'
    'cmVzcy5lcnJvciA9PT0gInN0cmluZyI7CiAgICAgICAgY29uc3QgcmV0cnlhYmxlID0gcmVzcG9uc2U/LnN0YXR1cyA9PT0g'
    'MjAwIHx8ICFyZXNwb25zZSB8fAogICAgICAgICAgKHJlc3BvbnNlLnN0YXR1cyA9PT0gNDI5ICYmIHByb2dyZXNzPy5lcnJv'
    'ciA9PT0gInJlbGF5LWJ1c3kiKTsKICAgICAgICBpZiAoIXRlcm1pbmFsICYmICFpbnRlcnJ1cHRlZFBvbGwgJiYgcmV0cnlh'
    'YmxlKSB7CiAgICAgICAgICBpbnRlcnJ1cHRlZFBvbGwgPSB0cnVlOwogICAgICAgICAgY29udGludWU7CiAgICAgICAgfQog'
    'ICAgICAgIHRocm93IG5ldyBBc3Npc3RhbnRFcnJvcihyZWxheUVycm9yTWVzc2FnZShwcm9ncmVzcz8uZXJyb3IsICLmj5Do'
    'r43lmajkuK3nu6fmnKrog73lj5blvpfmqKHlnovlm57lpI0iKSk7CiAgICAgIH0KICAgICAgaW50ZXJydXB0ZWRQb2xsID0g'
    'ZmFsc2U7CiAgICB9CiAgICBpZiAodmFsaWQoKSkgdGhyb3cgbmV3IEFzc2lzdGFudEVycm9yKCLmqKHlnovor7fmsYLotoXm'
    'l7YiKTsKICB9IGZpbmFsbHkgewogICAgY29uc3QgY2xlYW51cCA9IHRlcm1pbmFsID8geyBpZDogam9iLmlkLCBhY2s6IHRy'
    'dWUgfSA6IHsgaWQ6IGpvYi5pZCB9OwogICAgdm9pZCByZWxheUJyaWRnZVJlcXVlc3Qoc2Vzc2lvbiwgIi9haS1yZWxheS9j'
    'YW5jZWwiLCB7CiAgICAgIG1ldGhvZDogIlBPU1QiLCB0aW1lb3V0OiA1MDAwLCBib2R5OiBjbGVhbnVwLCBqb2JUb2tlbjog'
    'am9iLmpvYlRva2VuLAogICAgfSwgKCkgPT4gdHJ1ZSkuY2F0Y2goKCkgPT4ge30pOwogIH0KfQoKZnVuY3Rpb24gdHJhbnNs'
    'YXRlZFBheWxvYWQoc25hcHNob3QsIGVudHJ5KSB7CiAgcmV0dXJuIHsKICAgIHRyYWNrS2V5OiB0cmFja0tleShzbmFwc2hv'
    'dC50cmFjayksIHRyYWNrOiBzbmFwc2hvdC50cmFjaywgbHlyaWNPZmZzZXRNczogc25hcHNob3QubHlyaWNPZmZzZXRNcywK'
    'ICAgIGxpbmVzOiBzbmFwc2hvdC5saW5lcy5tYXAoKGxpbmUsIGluZGV4KSA9PiAoewogICAgICAuLi5saW5lLCB0cmFuc2xh'
    'dGVkTHlyaWM6IGVudHJ5LmxpbmVzW2luZGV4XT8udHJhbnNsYXRlZEx5cmljIHx8IHRleHQobGluZS50cmFuc2xhdGVkTHly'
    'aWMpLAogICAgfSkpLAogIH07Cn0KCmFzeW5jIGZ1bmN0aW9uIHB1c2hUcmFuc2xhdGlvbihzbmFwc2hvdCwgZW50cnksIGlz'
    'U3RpbGxWYWxpZCkgewogIGNvbnN0IGNhblB1c2ggPSAoKSA9PiBpc1N0aWxsVmFsaWQoKSAmJiBzZXR0aW5nKCJzeW5jVHJh'
    'bnNsYXRpb25Ub0xpbWJ1cyIpICYmCiAgICBzbmFwc2hvdC5nZW5lcmF0aW9uID09PSB0cmFja0dlbmVyYXRpb24gJiYgY3Vy'
    'cmVudEx5cmljcz8ua2V5ID09PSBzbmFwc2hvdC5rZXk7CiAgaWYgKCFjYW5QdXNoKCkpIHJldHVybjsKICBjb25zdCBzZXNz'
    'aW9uID0gY3VycmVudEJyaWRnZVNlc3Npb24oKTsKICB0cnkgewogICAgbGV0IHJlcGFpcmVkUGFpciA9IGZhbHNlOwogICAg'
    'bGV0IHJldHJpZWRUcmFjayA9IGZhbHNlOwogICAgd2hpbGUgKGNhblB1c2goKSkgewogICAgICBjb25zdCB0b2tlbiA9IGF3'
    'YWl0IHBhaXJCcmlkZ2Uoc2Vzc2lvbik7CiAgICAgIGlmICghdG9rZW4pIHJldHVybjsKICAgICAgY29uc3QgY2FwdHVyZSA9'
    'IGx5cmljQ2FwdHVyZTsKICAgICAgYXdhaXQgY2FwdHVyZTsKICAgICAgaWYgKGNhcHR1cmUgIT09IGx5cmljQ2FwdHVyZSkg'
    'cmV0dXJuOwogICAgICBjb25zdCBzZXF1ZW5jZSA9IGx5cmljU2VxdWVuY2U7CiAgICAgIGNvbnN0IG5vdyA9IGF3YWl0IHNw'
    'bGF5ZXIucGxheWVyLmdldE5vd1BsYXlpbmcoKTsKICAgICAgY29uc3QgbGF0ZXN0ID0gY3VycmVudEx5cmljczsKICAgICAg'
    'aWYgKCFjYW5QdXNoKCkgfHwgc29uZ0tleShub3c/LnRyYWNrKSAhPT0gc25hcHNob3Qua2V5IHx8IHNlcXVlbmNlICE9PSBs'
    'eXJpY1NlcXVlbmNlIHx8CiAgICAgICAgICBlbnRyeS5sYW5nICE9PSB0YXJnZXRMYW5ndWFnZSgpIHx8ICFzYW1lTHlyaWNU'
    'ZXh0KGVudHJ5LmxpbmVzLCBsYXRlc3QubGluZXMpIHx8CiAgICAgICAgICAhYnJpZGdlSXNDdXJyZW50KHNlc3Npb24pKSBy'
    'ZXR1cm47CiAgICAgIGNvbnN0IHsgc3RhdHVzLCBib2R5IH0gPSBhd2FpdCBwb3N0VG9CcmlkZ2Uoc2Vzc2lvbiwgIi9wdXNo'
    'LWFpLWx5cmljcyIsIHRva2VuLCB0cmFuc2xhdGVkUGF5bG9hZChsYXRlc3QsIGVudHJ5KSk7CiAgICAgIGlmIChzdGF0dXMg'
    'PT09IDQwMSkgewogICAgICAgIGludmFsaWRhdGVCcmlkZ2VUb2tlbihzZXNzaW9uLCB0b2tlbik7CiAgICAgICAgaWYgKHJl'
    'cGFpcmVkUGFpcikgcmV0dXJuOwogICAgICAgIHJlcGFpcmVkUGFpciA9IHRydWU7CiAgICAgIH0gZWxzZSBpZiAoc3RhdHVz'
    'ID09PSA0MDkgJiYgYm9keT8uZXJyb3IgPT09ICJ0cmFjay1ub3QtY3VycmVudCIgJiYgIXJldHJpZWRUcmFjaykgewogICAg'
    'ICAgIHJldHJpZWRUcmFjayA9IHRydWU7CiAgICAgICAgYXdhaXQgbmV3IFByb21pc2UoKHJlc29sdmUpID0+IHNldFRpbWVv'
    'dXQocmVzb2x2ZSwgNDUwKSk7CiAgICAgIH0gZWxzZSB7CiAgICAgICAgcmV0dXJuOwogICAgICB9CiAgICB9CiAgfSBjYXRj'
    'aCB7CiAgICAvLyBUaGUgdGVsZXByb21wdGVyIGNhbiBiZSBvZmZsaW5lIGluZGVwZW5kZW50bHkgb2YgdHJhbnNsYXRpb24u'
    'CiAgfQp9Cgpjb25zdCBzYXZlZEx5cmljU2lnbmF0dXJlcyA9IG5ldyBNYXAoKTsKY29uc3QgbHlyaWNTYXZlc0luUHJvZ3Jl'
    'c3MgPSBuZXcgTWFwKCk7Cgphc3luYyBmdW5jdGlvbiBzZW5kTHlyaWNTYXZlKHNlc3Npb24sIHBheWxvYWQsIGlzU3RpbGxW'
    'YWxpZCkgewogIHRyeSB7CiAgICBmb3IgKGxldCBhdHRlbXB0ID0gMDsgYXR0ZW1wdCA8IDI7IGF0dGVtcHQgKz0gMSkgewog'
    'ICAgICBjb25zdCB0b2tlbiA9IGF3YWl0IHBhaXJCcmlkZ2Uoc2Vzc2lvbik7CiAgICAgIGlmICghdG9rZW4pIHJldHVybiB7'
    'IG9rOiBmYWxzZSwgcmVhc29uOiAiYnJpZGdlLW9mZmxpbmUiIH07CiAgICAgIGlmICghYnJpZGdlSXNDdXJyZW50KHNlc3Np'
    'b24pIHx8ICFpc1N0aWxsVmFsaWQoKSkgcmV0dXJuIHsgb2s6IGZhbHNlLCByZWFzb246ICJjYW5jZWxsZWQiIH07CiAgICAg'
    'IGNvbnN0IHsgc3RhdHVzLCBib2R5IH0gPSBhd2FpdCBwb3N0VG9CcmlkZ2Uoc2Vzc2lvbiwgIi9zYXZlLWFpLWx5cmljIiwg'
    'dG9rZW4sIHBheWxvYWQpOwogICAgICBpZiAoc3RhdHVzID09PSA0MDEpIHsKICAgICAgICBpbnZhbGlkYXRlQnJpZGdlVG9r'
    'ZW4oc2Vzc2lvbiwgdG9rZW4pOwogICAgICAgIGNvbnRpbnVlOwogICAgICB9CiAgICAgIGNvbnN0IHJlc3VsdCA9IHJlc3Bv'
    'bnNlT2JqZWN0KGJvZHkpOwogICAgICBpZiAoc3RhdHVzID09PSAyMDAgJiYgcmVzdWx0Py5vayA9PT0gdHJ1ZSkgcmV0dXJu'
    'IHJlc3VsdDsKICAgICAgcmV0dXJuIHsgb2s6IGZhbHNlLCByZWFzb246IHRleHQocmVzdWx0Py5yZWFzb24gPz8gcmVzdWx0'
    'Py5lcnJvcikgfHwgIndyaXRlLWZhaWxlZCIgfTsKICAgIH0KICAgIHJldHVybiB7IG9rOiBmYWxzZSwgcmVhc29uOiAiaW52'
    'YWxpZC1wYWlyaW5nIiB9OwogIH0gY2F0Y2ggewogICAgcmV0dXJuIHsgb2s6IGZhbHNlLCByZWFzb246ICJicmlkZ2Utb2Zm'
    'bGluZSIgfTsKICB9Cn0KCmFzeW5jIGZ1bmN0aW9uIHNhdmVUcmFuc2xhdGVkTHlyaWNzKHNuYXBzaG90LCB7IGVudHJ5LCBt'
    'aXNzaW5nIH0sIGxhbmcsIGF1dG9tYXRpYywgaXNTdGlsbFZhbGlkLCBjb21tYW5kKSB7CiAgaWYgKG1pc3NpbmcgfHwgIWlz'
    'U3RpbGxWYWxpZCgpKSByZXR1cm4geyBvazogZmFsc2UsIHJlYXNvbjogImNhbmNlbGxlZCIgfTsKICBjb25zdCBzZXNzaW9u'
    'ID0gY3VycmVudEJyaWRnZVNlc3Npb24oKTsKICBjb25zdCBwYXlsb2FkID0geyAuLi50cmFuc2xhdGVkUGF5bG9hZChzbmFw'
    'c2hvdCwgZW50cnkpLCB0YXJnZXRMYW5nOiBsYW5nLCBhdXRvbWF0aWMgfTsKICBpZiAoY29tbWFuZCkgT2JqZWN0LmFzc2ln'
    'bihwYXlsb2FkLCB7IHJlcXVlc3RJZDogY29tbWFuZC5pZCwgY2xhaW1Ub2tlbjogY29tbWFuZC5jbGFpbVRva2VuIH0pOwog'
    'IGNvbnN0IGtleSA9IEpTT04uc3RyaW5naWZ5KFtzZXNzaW9uLnBvcnQsIHNuYXBzaG90LnRyYWNrLnNvdXJjZSwgc25hcHNo'
    'b3Qua2V5LCBsYW5nXSk7CiAgY29uc3Qgc2lnbmF0dXJlID0gSlNPTi5zdHJpbmdpZnkoW3BheWxvYWQudHJhY2ssIHBheWxv'
    'YWQubGluZXNdKTsKICBjb25zdCBzYXZlZCA9IGF1dG9tYXRpYyAmJiBzYXZlZEx5cmljU2lnbmF0dXJlcy5nZXQoa2V5KTsK'
    'ICBpZiAoc2F2ZWQ/LnNpZ25hdHVyZSA9PT0gc2lnbmF0dXJlKSByZXR1cm4gc2F2ZWQucmVzdWx0OwogIGNvbnN0IHBlbmRp'
    'bmdLZXkgPSBKU09OLnN0cmluZ2lmeShba2V5LCBzaWduYXR1cmVdKTsKICBpZiAoYXV0b21hdGljICYmIGx5cmljU2F2ZXNJ'
    'blByb2dyZXNzLmhhcyhwZW5kaW5nS2V5KSkgcmV0dXJuIGx5cmljU2F2ZXNJblByb2dyZXNzLmdldChwZW5kaW5nS2V5KTsK'
    'ICBjb25zdCBqb2IgPSAoYXN5bmMgKCkgPT4gewogICAgY29uc3QgcmVzdWx0ID0gYXdhaXQgc2VuZEx5cmljU2F2ZShzZXNz'
    'aW9uLCBwYXlsb2FkLCBpc1N0aWxsVmFsaWQpOwogICAgaWYgKHJlc3VsdC5vaykgewogICAgICBjb25zdCB7IHR0bWwsIC4u'
    'LnNhdmVkUmVzdWx0IH0gPSByZXN1bHQ7CiAgICAgIGlmIChhdXRvbWF0aWMpIHsKICAgICAgICBzYXZlZEx5cmljU2lnbmF0'
    'dXJlcy5kZWxldGUoa2V5KTsKICAgICAgICBzYXZlZEx5cmljU2lnbmF0dXJlcy5zZXQoa2V5LCB7IHNpZ25hdHVyZSwgcmVz'
    'dWx0OiBzYXZlZFJlc3VsdCB9KTsKICAgICAgICBpZiAoc2F2ZWRMeXJpY1NpZ25hdHVyZXMuc2l6ZSA+IDYwKSBzYXZlZEx5'
    'cmljU2lnbmF0dXJlcy5kZWxldGUoc2F2ZWRMeXJpY1NpZ25hdHVyZXMua2V5cygpLm5leHQoKS52YWx1ZSk7CiAgICAgIH0K'
    'ICAgICAgaWYgKHR5cGVvZiB0dG1sID09PSAic3RyaW5nIiAmJiB0dG1sLmxlbmd0aCA8PSBNQVhfTU9ERUxfVEVYVCAmJgog'
    'ICAgICAgICAgYXdhaXQgbHlyaWNDYWNoZS5nZXQoc25hcHNob3Qua2V5KSA9PT0gZW50cnkpIHsKICAgICAgICBhd2FpdCBs'
    'eXJpY0NhY2hlLnNldChzbmFwc2hvdC5rZXksIHsgLi4uZW50cnksIHR0bWwgfSk7CiAgICAgIH0KICAgIH0KICAgIHJldHVy'
    'biByZXN1bHQ7CiAgfSkoKTsKICBpZiAoIWF1dG9tYXRpYykgcmV0dXJuIGpvYjsKICBjb25zdCBwZW5kaW5nID0gam9iLmZp'
    'bmFsbHkoKCkgPT4gbHlyaWNTYXZlc0luUHJvZ3Jlc3MuZGVsZXRlKHBlbmRpbmdLZXkpKTsKICBseXJpY1NhdmVzSW5Qcm9n'
    'cmVzcy5zZXQocGVuZGluZ0tleSwgcGVuZGluZyk7CiAgcmV0dXJuIHBlbmRpbmc7Cn0KCmFzeW5jIGZ1bmN0aW9uIHB1c2hS'
    'ZXZpZXcocGF5bG9hZCwgaXNTdGlsbFZhbGlkKSB7CiAgY29uc3QgZW5hYmxlZCA9ICgpID0+IHBheWxvYWQucmVxdWVzdElk'
    'IHx8IHNldHRpbmcoInN5bmNSZXZpZXdUb0xpbWJ1cyIpOwogIGlmICghZW5hYmxlZCgpIHx8ICFpc1N0aWxsVmFsaWQoKSkg'
    'cmV0dXJuIGZhbHNlOwogIGNvbnN0IHNlc3Npb24gPSBjdXJyZW50QnJpZGdlU2Vzc2lvbigpOwogIHRyeSB7CiAgICBmb3Ig'
    'KGxldCBhdHRlbXB0ID0gMDsgYXR0ZW1wdCA8IDI7IGF0dGVtcHQgKz0gMSkgewogICAgICBjb25zdCB0b2tlbiA9IGF3YWl0'
    'IHBhaXJCcmlkZ2Uoc2Vzc2lvbik7CiAgICAgIGlmICghdG9rZW4gfHwgIWJyaWRnZUlzQ3VycmVudChzZXNzaW9uKSB8fCAh'
    'ZW5hYmxlZCgpIHx8ICFpc1N0aWxsVmFsaWQoKSkgcmV0dXJuIGZhbHNlOwogICAgICBjb25zdCB7IHN0YXR1cywgYm9keSB9'
    'ID0gYXdhaXQgcG9zdFRvQnJpZGdlKHNlc3Npb24sICIvcHVzaC1haS1yZXZpZXciLCB0b2tlbiwgcGF5bG9hZCk7CiAgICAg'
    'IGlmIChzdGF0dXMgIT09IDQwMSkgcmV0dXJuIHN0YXR1cyA9PT0gMjAwICYmIHJlc3BvbnNlT2JqZWN0KGJvZHkpPy5vayA9'
    'PT0gdHJ1ZTsKICAgICAgaW52YWxpZGF0ZUJyaWRnZVRva2VuKHNlc3Npb24sIHRva2VuKTsKICAgIH0KICB9IGNhdGNoIHsK'
    'ICAgIC8vIFRoZSByZXZpZXcgcmVtYWlucyBhdmFpbGFibGUgZXZlbiB3aGVuIHRoZSBsb2NhbCBkZXNrdG9wIGJyaWRnZSBp'
    'cyBvZmZsaW5lLgogIH0KICByZXR1cm4gZmFsc2U7Cn0KCmZ1bmN0aW9uIGF1dG9UcmFuc2xhdGlvbklzQ3VycmVudChzbmFw'
    'c2hvdCwgbGFuZykgewogIHJldHVybiBzZXR0aW5nKCJhdXRvVHJhbnNsYXRlTHlyaWNzIikgJiYgbGFuZyA9PT0gdGFyZ2V0'
    'TGFuZ3VhZ2UoKSAmJgogICAgc25hcHNob3QuZ2VuZXJhdGlvbiA9PT0gdHJhY2tHZW5lcmF0aW9uICYmIGN1cnJlbnRMeXJp'
    'Y3M/LmtleSA9PT0gc25hcHNob3Qua2V5ICYmCiAgICBzYW1lTHlyaWNUZXh0KGN1cnJlbnRMeXJpY3MubGluZXMsIHNuYXBz'
    'aG90LmxpbmVzKTsKfQoKYXN5bmMgZnVuY3Rpb24gdHJhbnNsYXRlTHlyaWNzKHNuYXBzaG90LCBjb25maWcsIGxhbmcsIG1h'
    'bnVhbCA9IGZhbHNlLCBjYW5Db250aW51ZSA9ICgpID0+IHRydWUpIHsKICBjb25zdCBqb2JLZXkgPSBKU09OLnN0cmluZ2lm'
    'eShbc25hcHNob3Qua2V5LCBzbmFwc2hvdC5nZW5lcmF0aW9uLCBsYW5nLCBzbmFwc2hvdC5saW5lcy5tYXAoKGxpbmUpID0+'
    'IGxpbmUudGV4dCldKTsKICBjb25zdCBleGlzdGluZyA9IHRyYW5zbGF0aW9uc0luUHJvZ3Jlc3MuZ2V0KGpvYktleSk7CiAg'
    'aWYgKGV4aXN0aW5nKSB7CiAgICBleGlzdGluZy5tYW51YWwgfHw9IG1hbnVhbDsKICAgIGNvbnN0IHJlc3VsdCA9IGF3YWl0'
    'IGV4aXN0aW5nLnByb21pc2U7CiAgICByZXR1cm4gbWFudWFsICYmIHJlc3VsdCA9PT0gdW5kZWZpbmVkICYmIGNhbkNvbnRp'
    'bnVlKCkgPwogICAgICB0cmFuc2xhdGVMeXJpY3Moc25hcHNob3QsIGNvbmZpZywgbGFuZywgdHJ1ZSwgY2FuQ29udGludWUp'
    'IDogcmVzdWx0OwogIH0KICBjb25zdCBqb2IgPSB7IG1hbnVhbCB9OwogIGNvbnN0IGlzU3RpbGxWYWxpZCA9ICgpID0+IGNh'
    'bkNvbnRpbnVlKCkgJiYgKGpvYi5tYW51YWwgfHwgYXV0b1RyYW5zbGF0aW9uSXNDdXJyZW50KHNuYXBzaG90LCBsYW5nKSk7'
    'CiAgam9iLnByb21pc2UgPSAoYXN5bmMgKCkgPT4gewogICAgY29uc3QgeyBrZXksIHRyYWNrLCBsaW5lcyB9ID0gc25hcHNo'
    'b3Q7CiAgICBsZXQgZW50cnkgPSBhd2FpdCBseXJpY0NhY2hlLmdldChrZXksICh2YWx1ZSkgPT4gdmFsdWUubGFuZyA9PT0g'
    'bGFuZyAmJiBzYW1lTHlyaWNUZXh0KHZhbHVlLmxpbmVzLCBsaW5lcykpOwogICAgaWYgKCFpc1N0aWxsVmFsaWQoKSkgcmV0'
    'dXJuOwogICAgbGV0IG1pc3NpbmcgPSAwOwogICAgaWYgKCFlbnRyeSkgewogICAgICBjb25zdCB0cmFuc2xhdGlvbnMgPSBh'
    'd2FpdCB0cmFuc2xhdGVMaW5lcyhjb25maWcsIGxpbmVzLCBsYW5nLCBpc1N0aWxsVmFsaWQpOwogICAgICBpZiAoIXRyYW5z'
    'bGF0aW9ucyB8fCAhaXNTdGlsbFZhbGlkKCkpIHJldHVybjsKICAgICAgZW50cnkgPSB7CiAgICAgICAga2V5LCBsYW5nLCBp'
    'bmZvOiBtdXNpY0luZm8odHJhY2spLCBkdXJhdGlvbk1zOiB0cmFjay5kdXJhdGlvbiwKICAgICAgICBsaW5lczogbGluZXMu'
    'bWFwKChsaW5lLCBpbmRleCkgPT4gewogICAgICAgICAgY29uc3QgdHJhbnNsYXRlZEx5cmljID0gdHJhbnNsYXRpb25zLmdl'
    'dChpbmRleCkgPz8gIiI7CiAgICAgICAgICBpZiAodGV4dChsaW5lLnRleHQpICYmICF0cmFuc2xhdGVkTHlyaWMpIG1pc3Np'
    'bmcgKz0gMTsKICAgICAgICAgIHJldHVybiB7IHN0YXJ0VGltZTogbGluZS5zdGFydFRpbWUsIHRleHQ6IGxpbmUudGV4dCwg'
    'dHJhbnNsYXRlZEx5cmljIH07CiAgICAgICAgfSksCiAgICAgIH07CiAgICAgIGlmICghbWlzc2luZykgYXdhaXQgbHlyaWND'
    'YWNoZS5zZXQoa2V5LCBlbnRyeSk7CiAgICB9IGVsc2UgaWYgKGxpbmVzLnNvbWUoKGxpbmUsIGluZGV4KSA9PiBsaW5lLnN0'
    'YXJ0VGltZSAhPT0gZW50cnkubGluZXNbaW5kZXhdLnN0YXJ0VGltZSkpIHsKICAgICAgZW50cnkgPSB7CiAgICAgICAgLi4u'
    'ZW50cnksIHR0bWw6IHVuZGVmaW5lZCwgbHlyaWM6IHVuZGVmaW5lZCwgdGx5cmljOiB1bmRlZmluZWQsCiAgICAgICAgbGlu'
    'ZXM6IGVudHJ5LmxpbmVzLm1hcCgobGluZSwgaW5kZXgpID0+ICh7IC4uLmxpbmUsIHN0YXJ0VGltZTogbGluZXNbaW5kZXhd'
    'LnN0YXJ0VGltZSB9KSksCiAgICAgIH07CiAgICAgIGF3YWl0IGx5cmljQ2FjaGUuc2V0KGtleSwgZW50cnkpOwogICAgfQog'
    'ICAgYXdhaXQgcHVzaFRyYW5zbGF0aW9uKHNuYXBzaG90LCBlbnRyeSwgaXNTdGlsbFZhbGlkKTsKICAgIHJldHVybiB7IGVu'
    'dHJ5LCBtaXNzaW5nIH07CiAgfSkoKS5maW5hbGx5KCgpID0+IHRyYW5zbGF0aW9uc0luUHJvZ3Jlc3MuZGVsZXRlKGpvYktl'
    'eSkpOwogIHRyYW5zbGF0aW9uc0luUHJvZ3Jlc3Muc2V0KGpvYktleSwgam9iKTsKICByZXR1cm4gam9iLnByb21pc2U7Cn0K'
    'CmZ1bmN0aW9uIGhhbmRsZUx5cmljQ2hhbmdlKHBheWxvYWQpIHsKICBjb25zdCBwZW5kaW5nID0gY2FwdHVyZUx5cmljcyhw'
    'YXlsb2FkLCB0cmFja0dlbmVyYXRpb24sICsrbHlyaWNTZXF1ZW5jZSk7CiAgbHlyaWNDYXB0dXJlID0gcGVuZGluZzsKICB2'
    'b2lkIHJ1bkFzeW5jVGFzaygiQUkg6Ieq5Yqo57+76K+RIiwgYXN5bmMgKCkgPT4gewogICAgY29uc3Qgc25hcHNob3QgPSBh'
    'd2FpdCBwZW5kaW5nOwogICAgaWYgKCFzbmFwc2hvdCB8fCBzbmFwc2hvdCAhPT0gY3VycmVudEx5cmljcyB8fCAhc2V0dGlu'
    'ZygiYXV0b1RyYW5zbGF0ZUx5cmljcyIpKSByZXR1cm47CiAgICBjb25zdCBsYW5nID0gdGFyZ2V0TGFuZ3VhZ2UoKTsKICAg'
    'IGlmIChza2lwQXV0b21hdGljVHJhbnNsYXRpb24oc25hcHNob3QubGluZXMsIGxhbmcpKSByZXR1cm47CiAgICB2b2lkIHF1'
    'ZXVlQXV0b1RyYW5zbGF0aW9uKGFzeW5jICgpID0+IHsKICAgICAgaWYgKCFhdXRvVHJhbnNsYXRpb25Jc0N1cnJlbnQoc25h'
    'cHNob3QsIGxhbmcpKSByZXR1cm47CiAgICAgIGNvbnN0IGNvbmZpZyA9IG1vZGVsQ29uZmlnKCk7CiAgICAgIGlmICghY29u'
    'ZmlnPy5lbmRwb2ludCkgcmV0dXJuOwogICAgICBjb25zdCByZXN1bHQgPSBhd2FpdCB0cmFuc2xhdGVMeXJpY3Moc25hcHNo'
    'b3QsIGNvbmZpZywgbGFuZyk7CiAgICAgIGNvbnN0IGNhblNhdmUgPSAoKSA9PiBzZXR0aW5nKCJhdXRvU2F2ZUx5cmljVG9Q'
    'bGF5ZXIiKSAmJiBhdXRvVHJhbnNsYXRpb25Jc0N1cnJlbnQoc25hcHNob3QsIGxhbmcpOwogICAgICBpZiAocmVzdWx0ICYm'
    'IGNhblNhdmUoKSkgYXdhaXQgc2F2ZVRyYW5zbGF0ZWRMeXJpY3Moc25hcHNob3QsIHJlc3VsdCwgbGFuZywgdHJ1ZSwgY2Fu'
    'U2F2ZSk7CiAgICB9KTsKICB9LCBmYWxzZSk7Cn0KCmFzeW5jIGZ1bmN0aW9uIG1hbnVhbFRyYW5zbGF0aW9uKHRyYWNrLCBj'
    'b25maWcsIHsgY29tbWFuZCwgaXNTdGlsbFZhbGlkID0gKCkgPT4gdHJ1ZSB9ID0ge30pIHsKICBhd2FpdCBseXJpY0NhcHR1'
    'cmU7CiAgY29uc3Qgc25hcHNob3QgPSBjdXJyZW50THlyaWNzOwogIGNvbnN0IHNlbGVjdGVkID0gc29uZ0tleSh0cmFjayk7'
    'CiAgaWYgKCFzbmFwc2hvdCB8fCAoc2VsZWN0ZWQgJiYgc25hcHNob3Qua2V5ICE9PSBzZWxlY3RlZCkgfHwgIXNuYXBzaG90'
    'LmxpbmVzLnNvbWUoKGxpbmUpID0+IHRleHQobGluZS50ZXh0KSkpIHsKICAgIHRocm93IG5ldyBBc3Npc3RhbnRFcnJvcigi'
    '6K+35YWI5pKt5pS+6KaB57+76K+R55qE5q2M5puy5bm2562J5b6F5Y6f5aeL5q2M6K+N5Yqg6L29Iik7CiAgfQogIGNvbnN0'
    'IGxhbmcgPSB0YXJnZXRMYW5ndWFnZSgpOwogIGlmICghaXNTdGlsbFZhbGlkKCkpIHJldHVybjsKICBjb25zdCByZXN1bHQg'
    'PSBhd2FpdCB0cmFuc2xhdGVMeXJpY3Moc25hcHNob3QsIGNvbmZpZywgbGFuZywgdHJ1ZSwgaXNTdGlsbFZhbGlkKTsKICBp'
    'ZiAoIXJlc3VsdCB8fCAhaXNTdGlsbFZhbGlkKCkpIHJldHVybjsKICBpZiAocmVzdWx0Lm1pc3NpbmcpIHsKICAgIGlmIChj'
    'b21tYW5kKSB0aHJvdyBuZXcgQXNzaXN0YW50RXJyb3IoIkFJIOivkeaWh+e8uuWwkSAiICsgcmVzdWx0Lm1pc3NpbmcgKyAi'
    'IOihjO+8jOaaguacquWbnuS8oCIpOwogICAgbm90aWZ5KCJBSSDmrYzor43nv7vor5Hlt7LlrozmiJDvvIwiICsgcmVzdWx0'
    'Lm1pc3NpbmcgKyAiIOihjOe8uuWwkeivkeaWhyIpOwogICAgcmV0dXJuOwogIH0KICBjb25zdCBzYXZlZCA9IGF3YWl0IHNh'
    'dmVUcmFuc2xhdGVkTHlyaWNzKHNuYXBzaG90LCByZXN1bHQsIGxhbmcsIGZhbHNlLCBpc1N0aWxsVmFsaWQsIGNvbW1hbmQp'
    'OwogIGNvbnN0IHRpdGxlID0gIuOAiiIgKyBtdXNpY0luZm8oc25hcHNob3QudHJhY2spLnRpdGxlLnNsaWNlKDAsIDgwKSAr'
    'ICLjgIsiOwogIGlmIChjb21tYW5kKSB7CiAgICBpZiAoIXNhdmVkLm9rKSB0aHJvdyBuZXcgQXNzaXN0YW50RXJyb3Ioc2F2'
    'ZWQucmVhc29uID09PSAiYnJpZGdlLW9mZmxpbmUiID8KICAgICAgIuivkeaWh+W3sue8k+WtmO+8jOS9huaPkOivjeWZqOi/'
    'nuaOpeW3suaWreW8gCIgOiAi6K+R5paH5bey57yT5a2Y77yM6K+35qOA5p+l5o+Q6K+N5Zmo5LiO5q2M6K+N55uu5b2VIik7'
    'CiAgICByZXR1cm4gc2F2ZWQubW9kZSA9PT0gInJlcG8iID8gdGl0bGUgKyAi5Y+M6K+t5q2M6K+N5bey5YaZ5YWl5pKt5pS+'
    '5Zmo5q2M6K+N5bqTIiA6IHRpdGxlICsgIuWPjOivreatjOivjeW3suS/neWtmOiHs+aaguWtmOebruW9lSI7CiAgfQogIGlm'
    'IChzYXZlZC5vayAmJiBzYXZlZC5tb2RlID09PSAicmVwbyIpIHsKICAgIG5vdGlmeSh0aXRsZSArICJBSSDlj4zor60gVFRN'
    'TCDlt7LlhpnlhaUgU1BsYXllci1OZXh0IOacrOWcsOatjOivjeW6k++8jOmHjeaSreaIluWIh+WbnuWNs+aYvuekuueugOS9'
    'k+S4reaWhyIpOwogIH0gZWxzZSBpZiAoc2F2ZWQub2sgJiYgc2F2ZWQubW9kZSA9PT0gInN0YWdpbmciKSB7CiAgICBub3Rp'
    'ZnkodGl0bGUgKyAiQUkg5Y+M6K+tIFRUTUwg5bey5L+d5a2Y6Iez5o+Q6K+N5Zmo5q2M6K+N55uu5b2V77yM6K+35ZyoIFNQ'
    'bGF5ZXItTmV4dOOAjOiuvue9riDihpIg5q2M6K+N6K6+572uIOKGkiDmnKzlnLDmrYzor43jgI3lvIDlkK/lubbmt7vliqDo'
    'r6Xnm67lvZUiKTsKICB9IGVsc2UgaWYgKHNhdmVkLnJlYXNvbiA9PT0gImJyaWRnZS1vZmZsaW5lIikgewogICAgbm90aWZ5'
    'KCLor5Hmloflt7LnvJPlrZjvvIzkvYbmj5Dor43lmajmnKrov5DooYzvvIzml6Dms5Xoh6rliqjlm57kvKDlhpnnm5giKTsK'
    'ICB9IGVsc2UgaWYgKHNhdmVkLnJlYXNvbiA9PT0gImF1dG8tc2F2ZS1kaXNhYmxlZCIgfHwgc2F2ZWQucmVhc29uID09PSAi'
    'Y2FuY2VsbGVkIikgewogICAgbm90aWZ5KCJBSSDmrYzor43nv7vor5Hlt7LlrozmiJAiKTsKICB9IGVsc2UgewogICAgbm90'
    'aWZ5KCLor5Hmloflt7LnvJPlrZjvvIzlm57kvKDlpLHotKXvvJoiICsgKHNhdmVkLnJlYXNvbiA9PT0gImx5cmljLWluZGV4'
    'LWNvcnJ1cHQiID8gIuaPkOivjeWZqOatjOivjee0ouW8leaNn+WdjyIgOiAi6K+35qOA5p+l5o+Q6K+N5Zmo5LiO5q2M6K+N'
    '55uu5b2VIikpOwogIH0KfQoKZnVuY3Rpb24gbHJjKGxpbmVzLCBmaWVsZCkgewogIHJldHVybiBsaW5lcy5tYXAoKGxpbmUp'
    'ID0+IHsKICAgIGNvbnN0IHRpbWUgPSBOdW1iZXIuaXNGaW5pdGUobGluZS5zdGFydFRpbWUpID8gTWF0aC5tYXgoMCwgTWF0'
    'aC5mbG9vcihsaW5lLnN0YXJ0VGltZSAvIDEwKSkgOiAwOwogICAgY29uc3QgbWludXRlcyA9IFN0cmluZyhNYXRoLmZsb29y'
    'KHRpbWUgLyA2MDAwKSkucGFkU3RhcnQoMiwgIjAiKTsKICAgIGNvbnN0IHNlY29uZHMgPSBTdHJpbmcoTWF0aC5mbG9vcih0'
    'aW1lIC8gMTAwKSAlIDYwKS5wYWRTdGFydCgyLCAiMCIpOwogICAgY29uc3QgZnJhY3Rpb24gPSBTdHJpbmcodGltZSAlIDEw'
    'MCkucGFkU3RhcnQoMiwgIjAiKTsKICAgIHJldHVybiAiWyIgKyBtaW51dGVzICsgIjoiICsgc2Vjb25kcyArICIuIiArIGZy'
    'YWN0aW9uICsgIl0iICsgU3RyaW5nKGxpbmVbZmllbGRdID8/ICIiKS5yZXBsYWNlKC9bXHJcbl0rL2csICIgIik7CiAgfSku'
    'am9pbigiXG4iKTsKfQoKYXN5bmMgZnVuY3Rpb24gc2VhcmNoQ2FjaGVkTHlyaWNzKHsgc291cmNlLCBrZXl3b3JkLCBwYWdl'
    'ID0gMSwgbGltaXQgPSAyMCB9KSB7CiAgaWYgKHNvdXJjZSAhPT0gTFlSSUNfU09VUkNFKSByZXR1cm4geyBsaXN0OiBbXSB9'
    'OwogIGNvbnN0IHF1ZXJ5ID0gbm9ybWFsaXplKHRleHQoa2V5d29yZCkpOwogIGNvbnN0IGxhbmcgPSB0YXJnZXRMYW5ndWFn'
    'ZSgpOwogIGNvbnN0IGVudHJpZXMgPSAoYXdhaXQgbHlyaWNDYWNoZS52YWx1ZXMoKSkuZmlsdGVyKCh7IGluZm8sIGxhbmc6'
    'IGNhY2hlZExhbmcgfSkgPT4gewogICAgaWYgKGNhY2hlZExhbmcgIT09IGxhbmcgfHwgIWluZm8pIHJldHVybiBmYWxzZTsK'
    'ICAgIGNvbnN0IGZpZWxkcyA9IFtpbmZvLnRpdGxlLCBpbmZvLmFydGlzdCwgaW5mby50aXRsZSArIGluZm8uYXJ0aXN0LCBp'
    'bmZvLmFydGlzdCArIGluZm8udGl0bGVdLm1hcChub3JtYWxpemUpOwogICAgcmV0dXJuICFxdWVyeSB8fCBmaWVsZHMuc29t'
    'ZSgoZmllbGQpID0+IGZpZWxkLmluY2x1ZGVzKHF1ZXJ5KSk7CiAgfSk7CiAgY29uc3Qgc2l6ZSA9IE1hdGgubWF4KDEsIE1h'
    'dGgubWluKDUwLCBNYXRoLnRydW5jKGxpbWl0KSB8fCAyMCkpOwogIGNvbnN0IG9mZnNldCA9IChNYXRoLm1heCgxLCBNYXRo'
    'LnRydW5jKHBhZ2UpIHx8IDEpIC0gMSkgKiBzaXplOwogIGNvbnN0IGxpc3QgPSBlbnRyaWVzLnNsaWNlKG9mZnNldCwgb2Zm'
    'c2V0ICsgc2l6ZSkubWFwKCh7IGtleSwgaW5mbywgZHVyYXRpb25NcyB9KSA9PiAoewogICAgaWQ6IGtleSwgbmFtZTogaW5m'
    'by50aXRsZSwgc2luZ2VyOiBpbmZvLmFydGlzdCwgYWxidW06IGluZm8uYWxidW0sIGR1cmF0aW9uTXMsCiAgfSkpOwogIHJl'
    'dHVybiB7IGxpc3QsIHRvdGFsOiBlbnRyaWVzLmxlbmd0aCwgaGFzTW9yZTogb2Zmc2V0ICsgbGlzdC5sZW5ndGggPCBlbnRy'
    'aWVzLmxlbmd0aCB9Owp9Cgphc3luYyBmdW5jdGlvbiByZWFkQ2FjaGVkTHlyaWNzKHsgc291cmNlLCBtdXNpY0luZm8gfSkg'
    'ewogIGlmIChzb3VyY2UgIT09IExZUklDX1NPVVJDRSkgcmV0dXJuIHsgbHlyaWM6ICIiIH07CiAgY29uc3QgaWQgPSBTdHJp'
    'bmcobXVzaWNJbmZvPy5pZCA/PyBtdXNpY0luZm8/LnNvbmdtaWQgPz8gIiIpLnRyaW0oKTsKICBsZXQga2V5ID0gL14oc3Jj'
    'fHBhdGgpOi8udGVzdChpZCkgPyBpZCA6IHNvbmdLZXkobXVzaWNJbmZvKTsKICBpZiAoaWQuc3RhcnRzV2l0aCgiaWQ6Iikp'
    'IHsKICAgIC8vIExlZ2FjeSBjYWxsZXJzIG1heSBvbmx5IHByb3ZpZGUgdGhlIHdpcmUgSUQuIE5ldmVyIGd1ZXNzIGJldHdl'
    'ZW4gdHdvIHByb3ZpZGVycy4KICAgIGNvbnN0IG1hdGNoZXMgPSAoYXdhaXQgbHlyaWNDYWNoZS52YWx1ZXMoKSkuZmlsdGVy'
    'KGUgPT4gZS5rZXk/LmVuZHNXaXRoKCJ8IiArIGlkKSk7CiAgICBpZiAobWF0Y2hlcy5sZW5ndGggIT09IDEpIHJldHVybiB7'
    'IGx5cmljOiAiIiB9OwogICAga2V5ID0gbWF0Y2hlc1swXS5rZXk7CiAgfQogIGNvbnN0IGxhbmcgPSB0YXJnZXRMYW5ndWFn'
    'ZSgpOwogIGNvbnN0IGVudHJ5ID0ga2V5ICYmIGF3YWl0IGx5cmljQ2FjaGUuZ2V0KGtleSwgKHZhbHVlKSA9PiB2YWx1ZS5s'
    'YW5nID09PSBsYW5nKTsKICBpZiAoIWVudHJ5KSByZXR1cm4geyBseXJpYzogIiIgfTsKICBjb25zdCBsaW5lcyA9IEFycmF5'
    'LmlzQXJyYXkoZW50cnkubGluZXMpID8gZW50cnkubGluZXMgOiBbXTsKICByZXR1cm4gewogICAgbHlyaWM6IHRleHQoZW50'
    'cnkudHRtbCkgfHwgdGV4dChlbnRyeS5seXJpYykgfHwgbHJjKGxpbmVzLCAidGV4dCIpLAogICAgdGx5cmljOiB0ZXh0KGVu'
    'dHJ5LnRseXJpYykgfHwgbHJjKGxpbmVzLCAidHJhbnNsYXRlZEx5cmljIiksCiAgfTsKfQoKbGV0IGNvbnNlY3V0aXZlU2tp'
    'cHMgPSAwOwpjb25zdCBxdWV1ZU1vb2RGaWx0ZXIgPSBsYXRlc3RUYXNrKCJBSSDmsJvlm7Tov4fmu6QiKTsKCmZ1bmN0aW9u'
    'IG1vb2RSdWxlKCkgewogIHJldHVybiBzZXR0aW5nKCJtb29kRmlsdGVyRW5hYmxlZCIpID8gdGV4dChzZXR0aW5nKCJtb29k'
    'RmlsdGVyUnVsZSIpKSA6ICIiOwp9Cgphc3luYyBmdW5jdGlvbiBmaWx0ZXJNb29kKHRyYWNrLCBrZXksIGdlbmVyYXRpb24s'
    'IHJ1bGUpIHsKICBjb25zdCBpc1N0aWxsVmFsaWQgPSAoKSA9PiBnZW5lcmF0aW9uID09PSB0cmFja0dlbmVyYXRpb24gJiYg'
    'cnVsZSA9PT0gbW9vZFJ1bGUoKTsKICBpZiAoIWlzU3RpbGxWYWxpZCgpKSByZXR1cm47CiAgY29uc3QgZGVjaXNpb24gPSBh'
    'd2FpdCBtb29kQ2FjaGUuZ2V0T3JDcmVhdGUoSlNPTi5zdHJpbmdpZnkoW3J1bGUsIGtleV0pLCBhc3luYyAoKSA9PiB7CiAg'
    'ICBjb25zdCBjb25maWcgPSBtb2RlbENvbmZpZygpOwogICAgaWYgKCFjb25maWc/LmVuZHBvaW50IHx8ICFpc1N0aWxsVmFs'
    'aWQoKSkgcmV0dXJuIHVuZGVmaW5lZDsKICAgIGNvbnN0IHJlc3BvbnNlID0gYXdhaXQgYXNrTW9kZWwoY29uZmlnLAogICAg'
    'ICAn5qC55o2u5rCb5Zu06KeE5YiZ5Yik5pat5q2M5puy44CC6K+B5o2u5LiN6Laz5YiZ5L+d55WZ44CC5Y+q6L+U5ZueIEpT'
    'T04geyJza2lwIjrluIPlsJTlgLwsInJlYXNvbiI6IueugOefreeQhueUsSJ944CCJywKICAgICAgeyBydWxlLCBzb25nOiBt'
    'dXNpY0luZm8odHJhY2spIH0sIDMwMCwgaXNTdGlsbFZhbGlkLAogICAgKTsKICAgIGlmICghaXNTdGlsbFZhbGlkKCkpIHJl'
    'dHVybiB1bmRlZmluZWQ7CiAgICByZXR1cm4gcGFyc2VNb2RlbEpzb24ocmVzcG9uc2UsICh2YWx1ZSkgPT4gdHlwZW9mIHZh'
    'bHVlPy5za2lwID09PSAiYm9vbGVhbiIgJiYgdHlwZW9mIHZhbHVlLnJlYXNvbiA9PT0gInN0cmluZyIpOwogIH0pOwogIGlm'
    'ICghZGVjaXNpb24gfHwgIWlzU3RpbGxWYWxpZCgpKSByZXR1cm47CiAgY29uc3Qgbm93ID0gYXdhaXQgc3BsYXllci5wbGF5'
    'ZXIuZ2V0Tm93UGxheWluZygpOwogIGlmICghaXNTdGlsbFZhbGlkKCkgfHwgc29uZ0tleShub3c/LnRyYWNrKSAhPT0ga2V5'
    'KSByZXR1cm47CiAgaWYgKCFkZWNpc2lvbi5za2lwKSB7CiAgICBjb25zZWN1dGl2ZVNraXBzID0gMDsKICAgIHJldHVybjsK'
    'ICB9CiAgaWYgKGNvbnNlY3V0aXZlU2tpcHMgPj0gMykgcmV0dXJuOwogIGNvbnNlY3V0aXZlU2tpcHMgKz0gMTsKICBjb25z'
    'dCB0cmlwcGVkID0gY29uc2VjdXRpdmVTa2lwcyA9PT0gMzsKICB0cnkgewogICAgYXdhaXQgc3BsYXllci5wbGF5ZXIubmV4'
    'dCgpOwogIH0gY2F0Y2ggKGVycm9yKSB7CiAgICBpZiAoZ2VuZXJhdGlvbiA9PT0gdHJhY2tHZW5lcmF0aW9uKSBjb25zZWN1'
    'dGl2ZVNraXBzIC09IDE7CiAgICB0aHJvdyBlcnJvcjsKICB9CiAgY29uc3QgcmVhc29uID0gdGV4dChkZWNpc2lvbi5yZWFz'
    'b24pLnNsaWNlKDAsIDIyMCkgfHwgIuS4jeespuWQiOW9k+WJjeawm+WbtOinhOWImSI7CiAgbm90aWZ5KCJBSSDmsJvlm7To'
    'v4fmu6Tlt7Lot7Pov4fjgIoiICsgbXVzaWNJbmZvKHRyYWNrKS50aXRsZS5zbGljZSgwLCA4MCkgKyAi44CL77yaIiArIHJl'
    'YXNvbiArCiAgICAodHJpcHBlZCA/ICLjgILlt7Lov57nu63ot7Pov4cgMyDpppbvvIzoh6rliqjliIfmrYzlt7LmmoLlgZzv'
    'vIznm7TliLDmkq3mlL7nrKblkIjop4TliJnnmoTmm7Lnm67jgIIiIDogIiIpKTsKfQoKZnVuY3Rpb24gaGFuZGxlVHJhY2tD'
    'aGFuZ2UoeyB0cmFjayB9KSB7CiAgY29uc3Qga2V5ID0gc29uZ0tleSh0cmFjayk7CiAgY29uc3QgcHJldmlvdXMgPSBzb25n'
    'S2V5KGN1cnJlbnRUcmFjayk7CiAgY29uc3QgZmlyc3RTbmFwc2hvdCA9IGN1cnJlbnRUcmFjayA9PT0gdW5kZWZpbmVkOwog'
    'IGN1cnJlbnRUcmFjayA9IHRyYWNrOwogIGlmIChrZXkgPT09IHByZXZpb3VzKSByZXR1cm47CiAgLy8gVGhlIGluaXRpYWwg'
    'dHJhY2sgc25hcHNob3QgY2FuIGFycml2ZSBhZnRlciB0aGUgbWF0Y2hpbmcgbHlyaWMgc25hcHNob3QuCiAgaWYgKCFmaXJz'
    'dFNuYXBzaG90IHx8IChjdXJyZW50THlyaWNzICYmIGN1cnJlbnRMeXJpY3Mua2V5ICE9PSBrZXkpKSB7CiAgICBjdXJyZW50'
    'THlyaWNzID0gbnVsbDsKICAgIGx5cmljQ2FwdHVyZSA9IG51bGw7CiAgICB0cmFja0dlbmVyYXRpb24gKz0gMTsKICB9CiAg'
    'aWYgKCFrZXkpIHJldHVybjsKICBoaXN0b3J5LnB1c2godHJhY2spOwogIGlmIChoaXN0b3J5Lmxlbmd0aCA+IDE1KSBoaXN0'
    'b3J5LnNoaWZ0KCk7CgogIGNvbnN0IHJ1bGUgPSBtb29kUnVsZSgpOwogIGNvbnN0IGdlbmVyYXRpb24gPSB0cmFja0dlbmVy'
    'YXRpb247CiAgaWYgKHJ1bGUpIHZvaWQgcXVldWVNb29kRmlsdGVyKCgpID0+IGZpbHRlck1vb2QodHJhY2ssIGtleSwgZ2Vu'
    'ZXJhdGlvbiwgcnVsZSkpOwogIGlmIChzZXR0aW5nKCJhdXRvSW5zaWdodEVuYWJsZWQiKSkgewogICAgdm9pZCBxdWV1ZUF1'
    'dG9JbnNpZ2h0KGFzeW5jICgpID0+IHsKICAgICAgY29uc3QgaXNTdGlsbFZhbGlkID0gKCkgPT4gZ2VuZXJhdGlvbiA9PT0g'
    'dHJhY2tHZW5lcmF0aW9uICYmIHNldHRpbmcoImF1dG9JbnNpZ2h0RW5hYmxlZCIpOwogICAgICBpZiAoIWlzU3RpbGxWYWxp'
    'ZCgpKSByZXR1cm47CiAgICAgIGNvbnN0IGNvbmZpZyA9IG1vZGVsQ29uZmlnKCk7CiAgICAgIGlmICghY29uZmlnPy5lbmRw'
    'b2ludCkgcmV0dXJuOwogICAgICBjb25zdCBtZXNzYWdlID0gYXdhaXQgc29uZ0luc2lnaHQodHJhY2ssIGNvbmZpZywgaXNT'
    'dGlsbFZhbGlkKTsKICAgICAgaWYgKG1lc3NhZ2UgJiYgaXNTdGlsbFZhbGlkKCkpIG5vdGlmeShtZXNzYWdlKTsKICAgIH0p'
    'OwogIH0KICBpZiAoIXJlY29tbWVuZGluZyAmJiBEYXRlLm5vdygpID49IHJhZGlvQ29vbGRvd25VbnRpbCAmJiBzZXR0aW5n'
    'KCJhdXRvUmFkaW9FbmFibGVkIikpIHsKICAgIGNvbnN0IGNvbmZpZyA9IG1vZGVsQ29uZmlnKCk7CiAgICBpZiAoY29uZmln'
    'Py5lbmRwb2ludCkgc3RhcnRSZWNvbW1lbmRhdGlvbihjb25maWcsIG51bGwsICJlbmQiKTsKICB9Cn0KCmNvbnN0IHJldmll'
    'd1Byb2R1Y2VyID0gbmV3QnJpZGdlQ2xpZW50KCk7CmNvbnN0IGFjdGl2ZVJldmlld3MgPSBuZXcgTWFwKCk7CmxldCByZXZp'
    'ZXdTZXF1ZW5jZSA9IDA7Cgphc3luYyBmdW5jdGlvbiBzb25nSW5zaWdodCh0cmFjaywgY29uZmlnLCBpc1N0aWxsVmFsaWQs'
    'IHsgZm9yY2VSZWZyZXNoID0gZmFsc2UsIGNvbW1hbmQgfSA9IHt9KSB7CiAgY29uc3Qga2V5ID0gc29uZ0tleSh0cmFjayk7'
    'CiAgY29uc3QgaW5mbyA9IG11c2ljSW5mbyh0cmFjayk7CiAgaWYgKCFrZXkgfHwgIWluZm8udGl0bGUpIHRocm93IG5ldyBB'
    'c3Npc3RhbnRFcnJvcigi5rKh5pyJ5Y+v6K+E5Lu355qE5q2M5puyIik7CiAgbGV0IGdyb3VwID0gYWN0aXZlUmV2aWV3cy5n'
    'ZXQoa2V5KTsKICBpZiAoIWdyb3VwKSB7CiAgICBncm91cCA9IHsgY291bnQ6IDAsIHNlcXVlbmNlOiArK3Jldmlld1NlcXVl'
    'bmNlIH07CiAgICBhY3RpdmVSZXZpZXdzLnNldChrZXksIGdyb3VwKTsKICB9IGVsc2UgaWYgKGZvcmNlUmVmcmVzaCkgewog'
    'ICAgZ3JvdXAuc2VxdWVuY2UgPSArK3Jldmlld1NlcXVlbmNlOwogIH0KICBjb25zdCBzZXF1ZW5jZSA9IGdyb3VwLnNlcXVl'
    'bmNlOwogIGNvbnN0IGNhblByZXNlbnQgPSAoKSA9PiBzZXF1ZW5jZSA9PT0gZ3JvdXAuc2VxdWVuY2UgJiYgKCFpc1N0aWxs'
    'VmFsaWQgfHwgaXNTdGlsbFZhbGlkKCkpOwogIGdyb3VwLmNvdW50ICs9IDE7CiAgdHJ5IHsKICAgIHJldHVybiBhd2FpdCBw'
    'cm9kdWNlU29uZ0luc2lnaHQodHJhY2ssIGNvbmZpZywgaW5mbywga2V5LCBjYW5QcmVzZW50LCB7CiAgICAgIGZvcmNlUmVm'
    'cmVzaCwgY29tbWFuZCwgc2VxdWVuY2UsIG1hbnVhbDogIWlzU3RpbGxWYWxpZCwKICAgIH0pOwogIH0gZmluYWxseSB7CiAg'
    'ICBpZiAoLS1ncm91cC5jb3VudCA9PT0gMCkgYWN0aXZlUmV2aWV3cy5kZWxldGUoa2V5KTsKICB9Cn0KCmFzeW5jIGZ1bmN0'
    'aW9uIHByb2R1Y2VTb25nSW5zaWdodCh0cmFjaywgY29uZmlnLCBpbmZvLCBrZXksIGNhblByZXNlbnQsIHsgZm9yY2VSZWZy'
    'ZXNoLCBjb21tYW5kLCBzZXF1ZW5jZSwgbWFudWFsIH0pIHsKICBjb25zdCBwcm9kdWNlID0gYXN5bmMgKCkgPT4gewogICAg'
    'Y29uc3QgcmVzdWx0ID0gYXdhaXQgYXNrTW9kZWwoY29uZmlnLAogICAgICAi6K+35YaZ5LiA56+HIDI4MOKAkzUwMCDlrZfn'
    'moTnroDkvZPkuK3mlofkuZDor4TvvIznlKjnqbrooYzliIbmiJDmuIXmmbDmrrXokL3vvIzopobnm5bmm7Lpo47kuI7nvJbm'
    'm7LotKjmhJ/jgIHmsJvlm7TkuI7mg4Xnu6rnlLvpnaLjgIHlkKzmhJ/kuq7ngrnkuI7pgILlkIjnmoTogYblkKzlnLrmma/j'
    'gILotYTmlpnkuI3otrPml7bor7TmmI7mmK/lkKzmhJ/mjqjmtYvvvIzkuI3nvJbpgKDlj5HooYzog4zmma/miJbmrYzor43j'
    'gILnm7TmjqXnu5nlh7rmnIDnu4jnu5PmnpzvvIzpgb/lhY3lhpfplb/mgJ3ogIPjgIIiLAogICAgICBpbmZvLCAxNjAwLCBj'
    'YW5QcmVzZW50LAogICAgKTsKICAgIGlmIChyZXN1bHQgPT09IHVuZGVmaW5lZCkgcmV0dXJuOwogICAgcmV0dXJuIEFycmF5'
    'LmZyb20ocmVzdWx0LnJlcGxhY2UoL1xyXG4/L2csICJcbiIpKS5zbGljZSgwLCA0MDAwKS5qb2luKCIiKTsKICB9OwogIGxl'
    'dCBpbnNpZ2h0ID0gYXdhaXQgaW5zaWdodENhY2hlLmdldE9yQ3JlYXRlKGtleSwgKCkgPT4gY2FuUHJlc2VudCgpID8gcHJv'
    'ZHVjZSgpIDogdW5kZWZpbmVkLCB7IGZvcmNlUmVmcmVzaCB9KTsKICAvLyBBIG1hbnVhbCByZXF1ZXN0IGNhbiBqb2luIGFu'
    'IGF1dG9tYXRpYyByZXF1ZXN0IGp1c3QgYXMgdGhlIGxhdHRlciBpcyBjYW5jZWxsZWQuCiAgaWYgKGluc2lnaHQgPT09IHVu'
    'ZGVmaW5lZCAmJiBtYW51YWwgJiYgY2FuUHJlc2VudCgpKSBpbnNpZ2h0ID0gYXdhaXQgaW5zaWdodENhY2hlLmdldE9yQ3Jl'
    'YXRlKGtleSwgcHJvZHVjZSk7CiAgaWYgKGluc2lnaHQgPT09IHVuZGVmaW5lZCB8fCAhY2FuUHJlc2VudCgpKSByZXR1cm47'
    'CiAgY29uc3QgdGl0bGUgPSBBcnJheS5mcm9tKGluZm8udGl0bGUpLnNsaWNlKDAsIDQwKS5qb2luKCIiKTsKICBjb25zdCBz'
    'ZW50ID0gYXdhaXQgcHVzaFJldmlldyh7CiAgICB0cmFja0tleTogdHJhY2tLZXkodHJhY2spLAogICAgdHJhY2s6IHsgaWQ6'
    'IHRyYWNrLmlkID8/IG51bGwsIHNvdXJjZTogdHJhY2suc291cmNlLCB0aXRsZTogaW5mby50aXRsZSwgYXJ0aXN0czogdHJh'
    'Y2suYXJ0aXN0cyA/PyBbXSwgYWxidW06IHRyYWNrLmFsYnVtID8/IG51bGwgfSwKICAgIC4uLmluZm8sIHJldmlldzogaW5z'
    'aWdodCwgbW9kZWw6IGNvbmZpZy5tb2RlbCwgY3JlYXRlZEF0OiBEYXRlLm5vdygpLCBhdXRvU2hvdzogdHJ1ZSwKICAgIHJl'
    'dmlld1Byb2R1Y2VyLCByZXZpZXdTZXF1ZW5jZTogc2VxdWVuY2UsIHJlcXVlc3RJZDogY29tbWFuZD8uaWQsIGNsYWltVG9r'
    'ZW46IGNvbW1hbmQ/LmNsYWltVG9rZW4sCiAgfSwgY2FuUHJlc2VudCk7CiAgaWYgKCFjYW5QcmVzZW50KCkpIHJldHVybjsK'
    'ICBpZiAoc2VudCkgcmV0dXJuICLjgIoiICsgdGl0bGUgKyAi44CLQUkg5LmQ6K+E5bey6YCB6L6+5qGM6Z2i44CMQUkg5LmQ'
    '6K+E44CN56qX5Y+jIjsKICBpZiAoY29tbWFuZCkgdGhyb3cgbmV3IEFzc2lzdGFudEVycm9yKCLkuZDor4Tlt7LnvJPlrZjv'
    'vIzor7fmo4Dmn6Xmj5Dor43lmajov57mjqXkuI7ljoblj7LorrDlvZUiKTsKICBjb25zdCBzdW1tYXJ5ID0gQXJyYXkuZnJv'
    'bShpbnNpZ2h0LnJlcGxhY2UoL1xzKy9nLCAiICIpKTsKICByZXR1cm4gIuOAiiIgKyB0aXRsZSArICLjgIvor4Tku7fvvJoi'
    'ICsgc3VtbWFyeS5zbGljZSgwLCAzNTApLmpvaW4oIiIpICsgKHN1bW1hcnkubGVuZ3RoID4gMzUwID8gIuKApiIgOiAiIik7'
    'Cn0KCmZ1bmN0aW9uIHJlcXVpcmVNb2RlbENvbmZpZyhjb25maWcpIHsKICBpZiAoIWNvbmZpZz8uZW5kcG9pbnQpIHRocm93'
    'IG5ldyBBc3Npc3RhbnRFcnJvcihjb25maWc/LmVycm9yID8/IENPTkZJR19UT0FTVCk7CiAgcmV0dXJuIGNvbmZpZzsKfQoK'
    'YXN5bmMgZnVuY3Rpb24gdGVzdENvbm5lY3Rpb24oY29uZmlnKSB7CiAgcmVxdWlyZU1vZGVsQ29uZmlnKGNvbmZpZyk7CiAg'
    'Y29uc3Qgc3RhcnRlZCA9IERhdGUubm93KCk7CiAgYXdhaXQgYXNrTW9kZWwoY29uZmlnLCAi5LuF5Zue5aSNIE9L44CCIiwg'
    'eyB0ZXN0OiAicGluZyIgfSwgMjA0OCk7CiAgcmV0dXJuICJBSSDmqKHlnovov57mjqXmiJDlip8gwrcgIiArIGNvbmZpZy5t'
    'b2RlbC5zbGljZSgwLCAxMDApICsgIiDCtyAiICsgKERhdGUubm93KCkgLSBzdGFydGVkKSArICIgbXMiOwp9Cgphc3luYyBm'
    'dW5jdGlvbiByZXBvcnRSZXN1bHQobGFiZWwsIHRhc2ssIGxvZ1N1Y2Nlc3MgPSBmYWxzZSkgewogIGxldCBtZXNzYWdlOwog'
    'IHRyeSB7CiAgICBtZXNzYWdlID0gYXdhaXQgdGFzaygpOwogICAgaWYgKCFtZXNzYWdlKSB0aHJvdyBuZXcgQXNzaXN0YW50'
    'RXJyb3IoIuacquWPluW+l+e7k+aenCIpOwogICAgaWYgKGxvZ1N1Y2Nlc3MpIHNwbGF5ZXIubG9nLmluZm8obWVzc2FnZSk7'
    'CiAgfSBjYXRjaCAoZXJyb3IpIHsKICAgIG1lc3NhZ2UgPSB0YXNrRmFpbHVyZShsYWJlbCwgZXJyb3IpOwogICAgc3BsYXll'
    'ci5sb2cud2FybihtZXNzYWdlKTsKICB9CiAgbm90aWZ5KG1lc3NhZ2UpOwogIHJldHVybiBtZXNzYWdlOwp9CgpsZXQgY29u'
    'bmVjdGlvblRlc3RJblByb2dyZXNzID0gbnVsbDsKCmZ1bmN0aW9uIHN0YXJ0Q29ubmVjdGlvblRlc3QoY29uZmlnKSB7CiAg'
    'Y29ubmVjdGlvblRlc3RJblByb2dyZXNzID8/PSBQcm9taXNlLnJlc29sdmUoKQogICAgLnRoZW4oKCkgPT4gcmVwb3J0UmVz'
    'dWx0KCJBSSDmqKHlnovov57mjqXmtYvor5UiLCAoKSA9PiB0ZXN0Q29ubmVjdGlvbihjb25maWcpLCB0cnVlKSkKICAgIC5m'
    'aW5hbGx5KCgpID0+IHsgY29ubmVjdGlvblRlc3RJblByb2dyZXNzID0gbnVsbDsgfSk7CiAgcmV0dXJuIGNvbm5lY3Rpb25U'
    'ZXN0SW5Qcm9ncmVzczsKfQoKYXN5bmMgZnVuY3Rpb24gbm93UGxheWluZ1RyYWNrKCkgewogIGxldCB0cmFjayA9IGN1cnJl'
    'bnRUcmFjazsKICBpZiAoIXRyYWNrKSB7CiAgICBjb25zdCBub3cgPSBhd2FpdCBzcGxheWVyLnBsYXllci5nZXROb3dQbGF5'
    'aW5nKCkKICAgICAgLmNhdGNoKCgpID0+IHsgdGhyb3cgbmV3IEFzc2lzdGFudEVycm9yKCLml6Dms5Xor7vlj5blvZPliY3m'
    'kq3mlL7mrYzmm7IiKTsgfSk7CiAgICB0cmFjayA9IGN1cnJlbnRUcmFjayB8fCBub3c/LnRyYWNrOwogIH0KICByZXR1cm4g'
    'dHJhY2s7Cn0KCmFzeW5jIGZ1bmN0aW9uIGluc2lnaHRGb3JOb3dQbGF5aW5nKCkgewogIGNvbnN0IGNvbmZpZyA9IHJlcXVp'
    'cmVNb2RlbENvbmZpZyhtb2RlbENvbmZpZygpKTsKICByZXR1cm4gc29uZ0luc2lnaHQoYXdhaXQgbm93UGxheWluZ1RyYWNr'
    'KCksIGNvbmZpZyk7Cn0KCmxldCBjb21tYW5kUG9sbEdlbmVyYXRpb24gPSAwOwpsZXQgY29tbWFuZFBvbGxUaW1lcjsKbGV0'
    'IGNvbW1hbmRSZXRyeURlbGF5ID0gNTAwMDsKbGV0IGFjdGl2ZURlc2t0b3BDb21tYW5kOwoKYXN5bmMgZnVuY3Rpb24gcmVw'
    'b3J0RGVza3RvcENvbW1hbmQoc2Vzc2lvbiwgY29tbWFuZCwgcmVzdWx0LCBpc1N0aWxsVmFsaWQpIHsKICB0cnkgewogICAg'
    'Zm9yIChsZXQgYXR0ZW1wdCA9IDA7IGF0dGVtcHQgPCAyICYmIGlzU3RpbGxWYWxpZCgpOyBhdHRlbXB0ICs9IDEpIHsKICAg'
    'ICAgY29uc3QgdG9rZW4gPSBhd2FpdCBwYWlyQnJpZGdlKHNlc3Npb24pOwogICAgICBpZiAoIXRva2VuIHx8ICFpc1N0aWxs'
    'VmFsaWQoKSkgcmV0dXJuOwogICAgICBjb25zdCB7IHN0YXR1cywgYm9keSB9ID0gYXdhaXQgcG9zdFRvQnJpZGdlKHNlc3Np'
    'b24sICIvYWktY29tbWFuZC9yZXN1bHQiLCB0b2tlbiwgewogICAgICAgIGlkOiBjb21tYW5kLmlkLCBhY3Rpb246IGNvbW1h'
    'bmQuYWN0aW9uLCBjbGFpbVRva2VuOiBjb21tYW5kLmNsYWltVG9rZW4sIC4uLnJlc3VsdCwKICAgICAgfSk7CiAgICAgIGlm'
    'IChzdGF0dXMgIT09IDQwMSkgewogICAgICAgIGNvbnN0IHJlc3BvbnNlID0gcmVzcG9uc2VPYmplY3QoYm9keSk7CiAgICAg'
    'ICAgcmV0dXJuIHN0YXR1cyA9PT0gMjAwICYmIHJlc3BvbnNlPy5hY2NlcHRlZCA9PT0gdHJ1ZSA/IHJlc3BvbnNlIDogdW5k'
    'ZWZpbmVkOwogICAgICB9CiAgICAgIGludmFsaWRhdGVCcmlkZ2VUb2tlbihzZXNzaW9uLCB0b2tlbik7CiAgICB9CiAgfSBj'
    'YXRjaCB7CiAgICAvLyBUaGUgYnJpZGdlIGV4cGlyZXMgcmVxdWVzdHMgdGhhdCBsb3NlIHRoZWlyIGNvbm5lY3Rpb24uCiAg'
    'fQp9Cgpjb25zdCBjb21tYW5kRXhlY3V0aW9uTGltaXRzID0gewogIGdlbmVyYXRlX3JldmlldzogKHRpbWVvdXRTZWMpID0+'
    'IE1hdGgubWF4KDEyMDAwMCwgKHRpbWVvdXRTZWMgKyAzMCkgKiAxMDAwKSwKICB0cmFuc2xhdGVfbHlyaWM6ICh0aW1lb3V0'
    'U2VjKSA9PiBNYXRoLm1heCgyNDAwMDAsIE1hdGgubWluKDE4MDAwMDAsICh0aW1lb3V0U2VjICogMyArIDYwKSAqIDEwMDAp'
    'KSwKfTsKCmZ1bmN0aW9uIHJlbGVhc2VEZXNrdG9wQ29tbWFuZChydW4pIHsKICBpZiAoYWN0aXZlRGVza3RvcENvbW1hbmQg'
    'PT09IHJ1bikgewogICAgY2xlYXJUaW1lb3V0KHJ1bi50aW1lcik7CiAgICBhY3RpdmVEZXNrdG9wQ29tbWFuZCA9IHVuZGVm'
    'aW5lZDsKICB9Cn0KCmFzeW5jIGZ1bmN0aW9uIHJ1bkRlc2t0b3BDb21tYW5kKHNlc3Npb24sIGdlbmVyYXRpb24sIGNvbW1h'
    'bmQpIHsKICBjb25zdCBjb25uZWN0ZWQgPSAoKSA9PiBnZW5lcmF0aW9uID09PSBjb21tYW5kUG9sbEdlbmVyYXRpb24gJiYg'
    'YnJpZGdlSXNDdXJyZW50KHNlc3Npb24pOwogIGlmICghY29ubmVjdGVkKCkgfHwgdHlwZW9mIGNvbW1hbmQ/LmlkICE9PSAi'
    'c3RyaW5nIiB8fCAhL15bYS1mMC05XXszMn0kLy50ZXN0KGNvbW1hbmQuaWQpIHx8CiAgICAgIHR5cGVvZiBjb21tYW5kLmNs'
    'YWltVG9rZW4gIT09ICJzdHJpbmciIHx8ICEvXltBLVphLXowLTlfLV17NDN9JC8udGVzdChjb21tYW5kLmNsYWltVG9rZW4p'
    'IHx8CiAgICAgICFPYmplY3QuaGFzT3duKGNvbW1hbmRFeGVjdXRpb25MaW1pdHMsIGNvbW1hbmQuYWN0aW9uKSkgcmV0dXJu'
    'OwogIGlmIChhY3RpdmVEZXNrdG9wQ29tbWFuZD8uaWQgPT09IGNvbW1hbmQuaWQgJiYgYWN0aXZlRGVza3RvcENvbW1hbmQu'
    'Y2xhaW1Ub2tlbiA9PT0gY29tbWFuZC5jbGFpbVRva2VuKSByZXR1cm47CiAgaWYgKGFjdGl2ZURlc2t0b3BDb21tYW5kPy5p'
    'ZCA9PT0gY29tbWFuZC5pZCAmJiBhY3RpdmVEZXNrdG9wQ29tbWFuZC5kZWFkbGluZSA9PT0gSW5maW5pdHkpIHsKICAgIHJl'
    'bGVhc2VEZXNrdG9wQ29tbWFuZChhY3RpdmVEZXNrdG9wQ29tbWFuZCk7CiAgfQogIGlmIChhY3RpdmVEZXNrdG9wQ29tbWFu'
    'ZCkgewogICAgYXdhaXQgcmVwb3J0RGVza3RvcENvbW1hbmQoc2Vzc2lvbiwgY29tbWFuZCwgewogICAgICBvazogZmFsc2Us'
    'IHN0YXR1czogImVycm9yIiwgbWVzc2FnZTogIuS4iuS4gOmhuSBBSSDku7vliqHku43lnKjov5DooYzvvIzor7fnqI3lkI7l'
    'ho3or5XjgIIiLAogICAgfSwgY29ubmVjdGVkKTsKICAgIHJldHVybjsKICB9CiAgY29uc3QgcnVuID0geyBpZDogY29tbWFu'
    'ZC5pZCwgY2xhaW1Ub2tlbjogY29tbWFuZC5jbGFpbVRva2VuLCBkZWFkbGluZTogSW5maW5pdHkgfTsKICBhY3RpdmVEZXNr'
    'dG9wQ29tbWFuZCA9IHJ1bjsKICBjb25zdCBpc1N0aWxsVmFsaWQgPSAoKSA9PiBjb25uZWN0ZWQoKSAmJiBhY3RpdmVEZXNr'
    'dG9wQ29tbWFuZCA9PT0gcnVuICYmIERhdGUubm93KCkgPCBydW4uZGVhZGxpbmU7CiAgbGV0IHRyYWNrVGl0bGUgPSAiIiwg'
    'bWVzc2FnZSA9ICIiLCBvayA9IGZhbHNlOwogIHRyeSB7CiAgICBjb25zdCBjb25maWd1cmVkID0gbW9kZWxDb25maWcoKTsK'
    'ICAgIGNvbnN0IHRpbWVvdXRTZWMgPSBjb25maWd1cmVkPy5lbmRwb2ludCA/IGNvbmZpZ3VyZWQudGltZW91dFNlYyA6IHVu'
    'ZGVmaW5lZDsKICAgIGNvbnN0IGFjayA9IGF3YWl0IHJlcG9ydERlc2t0b3BDb21tYW5kKHNlc3Npb24sIGNvbW1hbmQsIHsK'
    'ICAgICAgb2s6IHRydWUsIHN0YXR1czogInJ1bm5pbmciLCBtZXNzYWdlOiAi5q2j5Zyo6K+75Y+W5b2T5YmN5q2M5puy4oCm'
    'IiwgdGltZW91dFNlYywKICAgIH0sIGlzU3RpbGxWYWxpZCk7CiAgICBpZiAoIWFjayB8fCAhaXNTdGlsbFZhbGlkKCkgfHwg'
    'IU51bWJlci5pc0Zpbml0ZShhY2sucmVtYWluaW5nTXMpIHx8IGFjay5yZW1haW5pbmdNcyA8PSAwKSByZXR1cm47CiAgICBj'
    'b25zdCBkdXJhdGlvbiA9IE1hdGgubWluKGNvbW1hbmRFeGVjdXRpb25MaW1pdHNbY29tbWFuZC5hY3Rpb25dKHRpbWVvdXRT'
    'ZWMgPz8gNjApLCBhY2sucmVtYWluaW5nTXMpOwogICAgcnVuLmRlYWRsaW5lID0gRGF0ZS5ub3coKSArIGR1cmF0aW9uOwog'
    'ICAgcnVuLnRpbWVyID0gc2V0VGltZW91dCgoKSA9PiByZWxlYXNlRGVza3RvcENvbW1hbmQocnVuKSwgZHVyYXRpb24pOwog'
    'ICAgcnVuLnRpbWVyPy51bnJlZj8uKCk7CiAgICBjb25zdCB0cmFjayA9IGF3YWl0IG5vd1BsYXlpbmdUcmFjaygpOwogICAg'
    'dHJhY2tUaXRsZSA9IEFycmF5LmZyb20obXVzaWNJbmZvKHRyYWNrKS50aXRsZSkuc2xpY2UoMCwgNTEyKS5qb2luKCIiKTsK'
    'ICAgIGlmICghdHJhY2tLZXkodHJhY2spIHx8ICF0cmFja1RpdGxlKSB0aHJvdyBuZXcgQXNzaXN0YW50RXJyb3IoIuW9k+WJ'
    'jeayoeacieaSreaUvuatjOabsiIpOwogICAgY29uc3QgY29uZmlnID0gcmVxdWlyZU1vZGVsQ29uZmlnKGNvbmZpZ3VyZWQp'
    'OwogICAgaWYgKCFpc1N0aWxsVmFsaWQoKSkgcmV0dXJuOwogICAgY29uc3Qgb3B0aW9ucyA9IHsgY29tbWFuZCwgZm9yY2VS'
    'ZWZyZXNoOiBjb21tYW5kLmZvcmNlUmVmcmVzaCA9PT0gdHJ1ZSwgaXNTdGlsbFZhbGlkIH07CiAgICBtZXNzYWdlID0gY29t'
    'bWFuZC5hY3Rpb24gPT09ICJnZW5lcmF0ZV9yZXZpZXciID8KICAgICAgYXdhaXQgc29uZ0luc2lnaHQodHJhY2ssIGNvbmZp'
    'ZywgaXNTdGlsbFZhbGlkLCBvcHRpb25zKSA6IGF3YWl0IG1hbnVhbFRyYW5zbGF0aW9uKHRyYWNrLCBjb25maWcsIG9wdGlv'
    'bnMpOwogICAgb2sgPSBCb29sZWFuKG1lc3NhZ2UpOwogIH0gY2F0Y2ggKGVycm9yKSB7CiAgICBtZXNzYWdlID0gdGFza0Zh'
    'aWx1cmUoY29tbWFuZC5hY3Rpb24gPT09ICJnZW5lcmF0ZV9yZXZpZXciID8gIkFJIOS5kOivhOeUn+aIkCIgOiAiQUkg5q2M'
    '6K+N57+76K+RIiwgZXJyb3IpOwogIH0gZmluYWxseSB7CiAgICBhd2FpdCByZXBvcnREZXNrdG9wQ29tbWFuZChzZXNzaW9u'
    'LCBjb21tYW5kLCB7CiAgICAgIG9rLCBzdGF0dXM6IG9rID8gImRvbmUiIDogImVycm9yIiwgbWVzc2FnZTogbWVzc2FnZSB8'
    'fCAiQUkg5Lu75Yqh5pyq5a6M5oiQ77yM6K+36YeN6K+V44CCIiwKICAgICAgdHJhY2tUaXRsZSwKICAgIH0sIGlzU3RpbGxW'
    'YWxpZCk7CiAgICByZWxlYXNlRGVza3RvcENvbW1hbmQocnVuKTsKICB9Cn0KCmZ1bmN0aW9uIHNjaGVkdWxlRGVza3RvcFBv'
    'bGwoZGVsYXksIGdlbmVyYXRpb24pIHsKICBjb21tYW5kUG9sbFRpbWVyID0gc2V0VGltZW91dCgoKSA9PiB7IHZvaWQgcG9s'
    'bERlc2t0b3BDb21tYW5kcyhnZW5lcmF0aW9uKTsgfSwgZGVsYXkpOwogIGNvbW1hbmRQb2xsVGltZXI/LnVucmVmPy4oKTsK'
    'fQoKYXN5bmMgZnVuY3Rpb24gcG9sbERlc2t0b3BDb21tYW5kcyhnZW5lcmF0aW9uKSB7CiAgaWYgKGdlbmVyYXRpb24gIT09'
    'IGNvbW1hbmRQb2xsR2VuZXJhdGlvbikgcmV0dXJuOwogIGNvbnN0IHNlc3Npb24gPSBjdXJyZW50QnJpZGdlU2Vzc2lvbigp'
    'OwogIGNvbnN0IGN1cnJlbnQgPSAoKSA9PiBnZW5lcmF0aW9uID09PSBjb21tYW5kUG9sbEdlbmVyYXRpb24gJiYgYnJpZGdl'
    'SXNDdXJyZW50KHNlc3Npb24pOwogIGxldCBvbmxpbmUgPSBmYWxzZTsKICB0cnkgewogICAgZm9yIChsZXQgYXR0ZW1wdCA9'
    'IDA7IGF0dGVtcHQgPCAyICYmIGN1cnJlbnQoKTsgYXR0ZW1wdCArPSAxKSB7CiAgICAgIGNvbnN0IHRva2VuID0gYXdhaXQg'
    'cGFpckJyaWRnZShzZXNzaW9uKTsKICAgICAgaWYgKCF0b2tlbiB8fCAhY3VycmVudCgpKSBicmVhazsKICAgICAgY29uc3Qg'
    'eyBzdGF0dXMsIGJvZHkgfSA9IGF3YWl0IHNwbGF5ZXIucmVxdWVzdChzZXNzaW9uLnVybCArICIvYWktY29tbWFuZC9wb2xs'
    'P3dhaXQ9MTIiLCB7CiAgICAgICAgbWV0aG9kOiAiR0VUIiwgaGVhZGVyczogeyAuLi5icmlkZ2VIZWFkZXJzKHNlc3Npb24p'
    'LCAiWC1MaW1idXMtVG9rZW4iOiB0b2tlbiB9LAogICAgICAgIHJlc3BvbnNlVHlwZTogImpzb24iLCB0aW1lb3V0OiAxODAw'
    'MCwKICAgICAgfSk7CiAgICAgIGlmICghY3VycmVudCgpKSByZXR1cm47CiAgICAgIGlmIChzdGF0dXMgPT09IDQwMSkgewog'
    'ICAgICAgIGludmFsaWRhdGVCcmlkZ2VUb2tlbihzZXNzaW9uLCB0b2tlbik7CiAgICAgICAgY29udGludWU7CiAgICAgIH0K'
    'ICAgICAgY29uc3QgcmVzcG9uc2UgPSByZXNwb25zZU9iamVjdChib2R5KTsKICAgICAgb25saW5lID0gc3RhdHVzID09PSAy'
    'MDAgJiYgcmVzcG9uc2U/Lm9rID09PSB0cnVlOwogICAgICBpZiAob25saW5lICYmIHJlc3BvbnNlLmNvbW1hbmQpIHZvaWQg'
    'cnVuRGVza3RvcENvbW1hbmQoc2Vzc2lvbiwgZ2VuZXJhdGlvbiwgcmVzcG9uc2UuY29tbWFuZCk7CiAgICAgIGJyZWFrOwog'
    'ICAgfQogIH0gY2F0Y2ggewogICAgLy8gT2ZmbGluZSBpcyBub3JtYWwgd2hlbiBvbmx5IHRoZSBwbGF5ZXIgaXMgb3Blbi4K'
    'ICB9IGZpbmFsbHkgewogICAgaWYgKGN1cnJlbnQoKSkgewogICAgICBjb25zdCBkZWxheSA9IG9ubGluZSA/IDI1MCA6IGNv'
    'bW1hbmRSZXRyeURlbGF5OwogICAgICBjb21tYW5kUmV0cnlEZWxheSA9IG9ubGluZSA/IDUwMDAgOiAxMDAwMDsKICAgICAg'
    'c2NoZWR1bGVEZXNrdG9wUG9sbChkZWxheSwgZ2VuZXJhdGlvbik7CiAgICB9CiAgfQp9CgpmdW5jdGlvbiByZXN0YXJ0RGVz'
    'a3RvcFBvbGwoKSB7CiAgY2xlYXJUaW1lb3V0KGNvbW1hbmRQb2xsVGltZXIpOwogIGlmIChhY3RpdmVEZXNrdG9wQ29tbWFu'
    'ZCkgcmVsZWFzZURlc2t0b3BDb21tYW5kKGFjdGl2ZURlc2t0b3BDb21tYW5kKTsKICBicmlkZ2VTZXNzaW9uID0gbnVsbDsK'
    'ICBjb21tYW5kUmV0cnlEZWxheSA9IDUwMDA7CiAgc2NoZWR1bGVEZXNrdG9wUG9sbCgwLCArK2NvbW1hbmRQb2xsR2VuZXJh'
    'dGlvbik7Cn0KCmFzeW5jIGZ1bmN0aW9uIG1lbnVSZXN1bHQodGFzaykgewogIGxldCB0aW1lcjsKICB0cnkgewogICAgY29u'
    'c3QgZGVhZGxpbmUgPSBuZXcgUHJvbWlzZSgocmVzb2x2ZSkgPT4gewogICAgICB0aW1lciA9IHNldFRpbWVvdXQoKCkgPT4g'
    'cmVzb2x2ZShNRU5VX1BFTkRJTkdfVE9BU1QpLCAxMTAwMCk7CiAgICB9KTsKICAgIHJldHVybiB7IHRvYXN0OiBhd2FpdCBQ'
    'cm9taXNlLnJhY2UoW3Rhc2ssIGRlYWRsaW5lXSkgfTsKICB9IGZpbmFsbHkgewogICAgY2xlYXJUaW1lb3V0KHRpbWVyKTsK'
    'ICB9Cn0KCmFzeW5jIGZ1bmN0aW9uIGhhbmRsZU1lbnUoeyBtZW51SWQsIHRyYWNrIH0pIHsKICBpZiAoIW1lbnVzLnNvbWUo'
    'KGl0ZW0pID0+IGl0ZW0uaWQgPT09IG1lbnVJZCkpIHJldHVybiB7fTsKICBjb25zdCBjb25maWcgPSBtb2RlbENvbmZpZygp'
    'OwogIGlmIChjb25maWc/LmVycm9yKSByZXR1cm4geyB0b2FzdDogY29uZmlnLmVycm9yIH07CiAgaWYgKCFjb25maWcpIHJl'
    'dHVybiB7IHRvYXN0OiBDT05GSUdfVE9BU1QgfTsKICBzd2l0Y2ggKG1lbnVJZCkgewogICAgY2FzZSAiYWlfcmVjb21tZW5k'
    'X25leHQiOgogICAgY2FzZSAiYWlfcmVjb21tZW5kX2VuZCI6CiAgICAgIGlmICghbXVzaWNJbmZvKHRyYWNrKS50aXRsZSkg'
    'cmV0dXJuIHsgdG9hc3Q6ICLor7flhYjpgInmi6nkuIDpppbmrYzmm7IiIH07CiAgICAgIGlmIChyZWNvbW1lbmRpbmcpIHJl'
    'dHVybiB7IHRvYXN0OiAi5bey5pyJIEFJIOaOqOiNkOS7u+WKoeato+WcqOi/m+ihjCIgfTsKICAgICAgc3RhcnRSZWNvbW1l'
    'bmRhdGlvbihjb25maWcsIHRyYWNrLCBtZW51SWQgPT09ICJhaV9yZWNvbW1lbmRfbmV4dCIgPyAibmV4dCIgOiAiZW5kIik7'
    'CiAgICAgIHJldHVybiB7IHRvYXN0OiAi5q2j5Zyo5p+l5om+IEFJIOaOqOiNkOeahOebuOS8vOatjOabsuKApiIgfTsKICAg'
    'IGNhc2UgImFpX3RyYW5zbGF0ZV9seXJpYyI6CiAgICBjYXNlICJhaV90cmFuc2xhdGVfYW5kX3NhdmUiOiB7CiAgICAgIGNv'
    'bnN0IGV4cGxpY2l0U2F2ZSA9IG1lbnVJZCA9PT0gImFpX3RyYW5zbGF0ZV9hbmRfc2F2ZSI7CiAgICAgIHZvaWQgcnVuQXN5'
    'bmNUYXNrKCJBSSDmrYzor43nv7vor5EiLCAoKSA9PiBtYW51YWxUcmFuc2xhdGlvbih0cmFjaywgY29uZmlnKSk7CiAgICAg'
    'IHJldHVybiB7IHRvYXN0OiBleHBsaWNpdFNhdmUgPyAi5q2j5Zyo57+76K+R5b2T5YmN5q2M5puy5bm25Zue5Lyg5pKt5pS+'
    '5Zmo4oCmIiA6ICLmraPlnKjlpITnkIblvZPliY3mrYzmm7LnmoTmrYzor43nv7vor5HigKYiIH07CiAgICB9CiAgICBjYXNl'
    'ICJhaV9zb25nX2luc2lnaHQiOgogICAgICByZXR1cm4gbWVudVJlc3VsdChyZXBvcnRSZXN1bHQoIkFJIOatjOabsuivhOS7'
    'tyIsICgpID0+IHNvbmdJbnNpZ2h0KHRyYWNrLCBjb25maWcpKSk7CiAgICBjYXNlICJhaV90ZXN0X2Nvbm5lY3Rpb24iOgog'
    'ICAgICByZXR1cm4gbWVudVJlc3VsdChzdGFydENvbm5lY3Rpb25UZXN0KGNvbmZpZykpOwogICAgZGVmYXVsdDoKICAgICAg'
    'cmV0dXJuIHt9OwogIH0KfQoKc3BsYXllci5yZWdpc3Rlcih7CiAgc291cmNlczogeyBbTFlSSUNfU09VUkNFXTogeyBuYW1l'
    'OiAiQUkg5Y+M6K+t57+76K+R5q2M6K+NIiwgYWN0aW9uczogWyJtdXNpY1NlYXJjaCIsICJtdXNpY0x5cmljIl0gfSB9LAog'
    'IGV2ZW50czogWyJ0cmFja0NoYW5nZSIsICJseXJpY0NoYW5nZSJdLAogIGNvbnRyb2xzOiB0cnVlLAogIG1lbnVzLAogIHNl'
    'dHRpbmdzLAp9KTsKc3BsYXllci5vbigibWVudUNsaWNrIiwgaGFuZGxlTWVudSk7CnNwbGF5ZXIub24oIm11c2ljU2VhcmNo'
    'Iiwgc2VhcmNoQ2FjaGVkTHlyaWNzKTsKc3BsYXllci5vbigibXVzaWNMeXJpYyIsIHJlYWRDYWNoZWRMeXJpY3MpOwpzcGxh'
    'eWVyLnBsYXllci5vbigidHJhY2tDaGFuZ2UiLCBoYW5kbGVUcmFja0NoYW5nZSk7CnNwbGF5ZXIucGxheWVyLm9uKCJseXJp'
    'Y0NoYW5nZSIsIGhhbmRsZUx5cmljQ2hhbmdlKTsKc3BsYXllci5vblNldHRpbmdDaGFuZ2UoInRlc3RDb25uZWN0aW9uVHJp'
    'Z2dlciIsICgpID0+IHsgdm9pZCBzdGFydENvbm5lY3Rpb25UZXN0KG1vZGVsQ29uZmlnKCkpOyB9KTsKc3BsYXllci5vblNl'
    'dHRpbmdDaGFuZ2UoImluc2lnaHROb3dUcmlnZ2VyIiwgKCkgPT4geyB2b2lkIHJlcG9ydFJlc3VsdCgiQUkg5q2M5puy6K+E'
    '5Lu3IiwgaW5zaWdodEZvck5vd1BsYXlpbmcpOyB9KTsKc3BsYXllci5vblNldHRpbmdDaGFuZ2UoImxpbWJ1c0JyaWRnZVBv'
    'cnQiLCByZXN0YXJ0RGVza3RvcFBvbGwpOwpzY2hlZHVsZURlc2t0b3BQb2xsKDEwMDAsIGNvbW1hbmRQb2xsR2VuZXJhdGlv'
    'bik7CnNwbGF5ZXIubG9nLmluZm8oIkxpbWJ1c0x5cmljIEFJIOmfs+S5kOWKqeaJiyB2MS41LjEg5bey5Yid5aeL5YyWIMK3'
    'IOaooeWei+mFjee9riIgKwogIChtb2RlbENvbmZpZygpPy5lbmRwb2ludCA/ICLlt7LlsLHnu6oiIDogIuacquWwsee7qiIp'
    'KTsK'
)
_SPLAYER_AI_INSTALL_LOCK = threading.Lock()
_SPLAYER_AI_INSTALL = {
    'lock': threading.Lock(), 'running': False, 'last_attempt': None, 'result': None,
}


def splayer_ai_plugin_source():
    """Return the bundled AI plugin without normalizing its line endings."""
    return base64.b64decode(_SPLAYER_AI_PLUGIN_B64).decode('utf-8')


def _splayer_ai_atomic_write(path, content, *, before_replace=None):
    import tempfile

    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode='wb', dir=os.path.dirname(path),
                                         prefix='.limbus-ai-', suffix='.tmp',
                                         delete=False) as fh:
            temp_path = fh.name
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        if before_replace is not None:
            before_replace()
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None:
            try:
                os.unlink(temp_path)
            except FileNotFoundError:
                pass


def splayer_export_ai_plugin(target_dir=None):
    """Export the bundled AI plugin with its public file name."""
    try:
        dest_dir = (os.path.abspath(str(target_dir)) if target_dir
                    else os.path.join(_config_root(), 'plugins'))
        os.makedirs(dest_dir, exist_ok=True)
        path = os.path.join(dest_dir, _SPLAYER_AI_PLUGIN_FILENAME)
        content = splayer_ai_plugin_source().encode('utf-8')
        _splayer_ai_atomic_write(path, content)
        log('已导出内置SPlayer AI音乐助手插件', detail='path=%s | bytes=%d' % (path, len(content)))
        return {'ok': True, 'path': path, 'bytes': len(content)}
    except Exception as exc:
        log('导出内置SPlayer AI音乐助手插件失败', exc=exc)
        return {'ok': False, 'reason': str(exc)}


def _splayer_parse_plugin_manifest(source, existing=None):
    """Build the SPlayer-Next registry entry from the script's leading comment."""
    import hashlib

    header = re.match(r'\ufeff?\s*/\*([\s\S]*?)\*/', source)
    if header is None:
        raise ValueError('SPlayer plugin manifest comment is missing')
    tags = {}
    for line in header[1].splitlines():
        item = re.match(r'\s*\*?\s*@(\w+)\s+(.+?)\s*$', line)
        if item:
            tags.setdefault(item[1], []).append(item[2])

    def tag(name, default=''):
        return tags.get(name, [default])[0]

    plugin_id = tag('id')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', plugin_id) or not tag('name'):
        raise ValueError('SPlayer plugin id or name is invalid')
    grants = ['network']
    for token in re.split(r'[\s,]+', ' '.join(tags.get('grant', []))):
        if token in ('network', 'control', 'ui', 'library', 'api') and token not in grants:
            grants.append(token)
    now = int(time.time() * 1000)
    entry = {
        'id': plugin_id, 'name': tag('name'), 'version': tag('version', '1.0.0'),
        'description': tag('description'), 'author': tag('author'), 'homepage': tag('homepage'),
        'apiLevel': int(tag('apiLevel', '1')), 'grant': grants,
        'hash': hashlib.sha1(source.encode('utf-8')).hexdigest(),
        'fileName': plugin_id + '.js', 'installedAt': now,
    }
    if existing is not None:
        entry['installedAt'] = existing.get('installedAt', now)
        entry['updatedAt'] = now
    return entry


def _splayer_compare_plugin_versions(installed, bundled):
    from itertools import zip_longest

    def parts(version):
        for part in str(version or '').split('.'):
            integer = re.match(r'^\s*([+-]?[0-9]+)', part)
            yield int(integer[1]) if integer else 0

    for left, right in zip_longest(parts(installed), parts(bundled), fillvalue=0):
        if left != right:
            return 1 if left > right else -1
    return 0


def _splayer_ai_read_bytes(path):
    try:
        with open(path, 'rb') as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def _splayer_ai_read_manifest(content):
    if content is None:
        return {'version': 1, 'plugins': {}}

    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError('duplicate manifest key: ' + key)
            obj[key] = value
        return obj

    def invalid_constant(token):
        raise ValueError('invalid JSON value: ' + token)

    manifest = json.loads(content.decode('utf-8'), object_pairs_hook=unique_object,
                          parse_constant=invalid_constant)
    if not isinstance(manifest, dict) or not isinstance(manifest.get('plugins'), dict):
        raise ValueError('invalid SPlayer plugin registry')
    plugins = manifest['plugins']
    if _SPLAYER_AI_PLUGIN_ID in plugins and not isinstance(plugins[_SPLAYER_AI_PLUGIN_ID], dict):
        raise ValueError('invalid SPlayer AI plugin entry')
    return manifest


def _splayer_install_ai_plugin_once(root, force):
    import hashlib

    manifest_path = os.path.join(root, 'manifest.json')
    old_manifest = _splayer_ai_read_bytes(manifest_path)
    try:
        manifest = _splayer_ai_read_manifest(old_manifest)
    except (ValueError, RecursionError) as exc:
        log('SPlayer插件清单损坏，已跳过AI音乐助手安装', detail='path=%s' % manifest_path, exc=exc)
        return {'ok': False, 'action': 'error', 'reason': 'manifest-corrupt'}

    source = splayer_ai_plugin_source()
    script = source.encode('utf-8')
    plugin_id = _SPLAYER_AI_PLUGIN_ID
    existing = manifest['plugins'].get(plugin_id)
    entry = _splayer_parse_plugin_manifest(source, existing)
    if entry['id'] != plugin_id:
        raise ValueError('Unexpected bundled AI plugin id')
    scripts_dir = os.path.join(root, 'scripts')
    script_path = os.path.join(scripts_dir, entry['fileName'])
    paths = {'plugin_id': plugin_id, 'script_path': script_path, 'manifest_path': manifest_path}
    if not force and existing is not None:
        version = _splayer_compare_plugin_versions(existing.get('version'), entry['version'])
        current = dict(paths, ok=True, action='up_to_date', version=existing.get('version'),
                       needs_restart=False)
        # Match the bootstrap's policy. A custom manifest path is user-owned.
        if existing.get('fileName') and existing['fileName'] != entry['fileName']:
            return dict(current, reason='local-changes')
        if version > 0 and os.path.isfile(script_path):
            return dict(current, reason='newer-installed')
        if version == 0:
            installed = _splayer_ai_read_bytes(script_path)
            if installed is not None and hashlib.sha1(installed).hexdigest() == entry['hash']:
                return current

    old_script = _splayer_ai_read_bytes(script_path)
    if not force and old_script is not None and old_script != script:
        known_hash = (existing or {}).get('hash')
        if not known_hash or hashlib.sha1(old_script).hexdigest() != known_hash:
            return dict(paths, ok=True, action='up_to_date', reason='local-changes',
                        version=(existing or {}).get('version'), needs_restart=False)
    manifest['plugins'][plugin_id] = {**(existing or {}), **entry}
    content = (json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
    os.makedirs(scripts_dir, exist_ok=True)
    os.makedirs(os.path.join(root, 'data'), exist_ok=True)

    def check_manifest():
        if _splayer_ai_read_bytes(manifest_path) != old_manifest:
            raise _SPlayerAIManifestChanged

    _splayer_ai_atomic_write(script_path, script, before_replace=check_manifest)
    try:
        _splayer_ai_atomic_write(manifest_path, content, before_replace=check_manifest)
    except Exception:
        try:
            if _splayer_ai_read_bytes(script_path) == script:
                if old_script is None:
                    os.unlink(script_path)
                else:
                    _splayer_ai_atomic_write(script_path, old_script)
        except OSError as exc:
            log('恢复SPlayer AI音乐助手脚本失败', detail='path=%s' % script_path, exc=exc)
            raise
        raise
    return dict(paths, ok=True, action='updated' if existing is not None else 'installed',
                version=entry['version'], needs_restart=True)


def _ensure_splayer_lyric_staging_dir():
    directory = splayer_lyric_staging_dir()
    try:
        os.makedirs(directory, exist_ok=True)
    except OSError as exc:
        log('创建SPlayer歌词暂存目录失败', detail='path=%s' % directory, exc=exc)


def splayer_auto_install_ai_plugin(plugins_root=None, force=False):
    """Install the bundled AI plugin while preserving the user's settings and registry."""
    with _SPLAYER_AI_INSTALL_LOCK:
        try:
            root = (plugins_root if plugins_root is not None
                    else _splayer_resolve_plugins_root(create_if_app_present=True))
            if root is None:
                return {'ok': False, 'action': 'skipped', 'reason': 'splayer-not-found'}
            root = os.path.abspath(os.fspath(root))
            for _ in range(3):
                try:
                    result = _splayer_install_ai_plugin_once(root, force)
                    if result.get('ok'):
                        _ensure_splayer_lyric_staging_dir()
                    return result
                except _SPlayerAIManifestChanged:
                    continue
            log('SPlayer插件清单持续变化，已跳过写入')
            return {'ok': False, 'action': 'error', 'reason': 'manifest-changed'}
        except Exception as exc:
            log('安装SPlayer AI音乐助手插件失败', exc=exc)
            return {'ok': False, 'action': 'error', 'reason': 'install-failed'}


class _SPlayerAIManifestChanged(Exception):
    pass


def _splayer_ai_install_message(result):
    if not result:
        return ''
    if result.get('ok'):
        if result.get('reason') == 'local-changes':
            return '检测到本地修改，已保留现有 AI 音乐助手插件。'
        if result.get('needs_restart'):
            return ('已自动安装 AI 音乐助手插件，重启 SPlayer-Next 后'
                    '在「插件管理」配置模型即可使用。')
        return 'AI 音乐助手插件已安装，可在 SPlayer-Next「插件管理」配置模型。'
    reason = result.get('reason')
    if reason == 'splayer-not-found':
        return '检测到 SPlayer-Next 的应用数据目录后，将自动安装 AI 音乐助手插件。'
    if reason == 'manifest-corrupt':
        return 'SPlayer-Next 插件清单损坏，已跳过 AI 音乐助手插件的自动安装。'
    return 'AI 音乐助手插件暂未安装，可稍后重试。'


def _splayer_trigger_ai_plugin_autoinstall(reason='online', async_run=True):
    state = _SPLAYER_AI_INSTALL
    with state['lock']:
        now = time.monotonic()
        result = state['result']
        last_attempt = state['last_attempt']
        if (state['running'] or (result and result.get('ok'))
                or (last_attempt is not None and now - last_attempt < 60)):
            return result
        state.update(running=True, last_attempt=now)

    def finish(result):
        with state['lock']:
            # A manual install may have written a newer successful result.
            if result.get('ok') or not (state['result'] or {}).get('ok'):
                state['result'] = result
            state['running'] = False
        detail = 'trigger=%s | action=%s | %s' % (
            reason, result.get('action'), result.get('script_path') or result.get('reason') or '-')
        log('SPlayer AI音乐助手自动安装', detail=detail)
        return result

    def install():
        try:
            result = splayer_auto_install_ai_plugin()
        except Exception as exc:
            log('SPlayer AI音乐助手自动安装失败', exc=exc)
            result = {'ok': False, 'action': 'error', 'reason': 'install-failed'}
        return finish(result)

    if not async_run:
        return install()
    try:
        threading.Thread(target=install, name='LimbusLyric-SPlayerAIInstall', daemon=True).start()
    except Exception as exc:
        log('SPlayer AI音乐助手安装线程启动失败', exc=exc)
        return finish({'ok': False, 'action': 'error', 'reason': 'thread-start-failed'})
    return None
# END LimbusLyric SPlayer AI plugin integration
# LimbusLyric AI workbench integration v1.4
# LimbusLyric AI workbench reliability integration


def splayer_builtin_plugin_source():
    """Return the UTF-8 source text of the built-in SPlayer-Next bridge plugin."""
    import base64
    return base64.b64decode(_SPLAYER_BUILTIN_PLUGIN_B64.encode('ascii')).decode('utf-8')


def splayer_export_builtin_plugin(target_dir=None):
    """Write the built-in ``limbus-lyric-bridge.js`` plugin file atomically."""
    try:
        if target_dir:
            dest_dir = os.path.abspath(str(target_dir))
        else:
            dest_dir = os.path.join(_config_root(), 'plugins')
        os.makedirs(dest_dir, exist_ok=True)
        dest_path = os.path.join(dest_dir, _SPLAYER_BUILTIN_PLUGIN_FILENAME)
        content = splayer_builtin_plugin_source()
        tmp_path = '%s.%d.%d.tmp' % (dest_path, os.getpid(), threading.get_ident())
        with open(tmp_path, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(content)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except Exception:
                pass
        os.replace(tmp_path, dest_path)
        log('已导出内置SPlayer插件', detail='path=%s | bytes=%d' % (dest_path, len(content.encode('utf-8'))))
        return {'ok': True, 'path': dest_path, 'bytes': len(content.encode('utf-8'))}
    except Exception as exc:
        log('导出内置SPlayer插件失败', exc=exc)
        return {'ok': False, 'reason': str(exc)}


def _sync_splayer_lyric_ready(panel, state, track_id='', revision=0):
    """1.18.0: put a freshly-ready SPlayer lyric on screen automatically.

    Two cases matter:

    * an already loaded track: reload its lyric through the host's mode-switch
      refetch, which keeps the current render mode and offset;
    * an imported track that started **without** any lyric: the host never filled
      ``_loaded_song`` and the auto-lyric attempt was throttled as a failure.
      The failure markers are cleared and ``_request_auto_track`` is re-armed so
      the just-selected lyric can bind immediately.
    """
    if getattr(panel, '_is_started', None) is False or getattr(panel, '_auto_armed', None) is False:
        return False
    checked = getattr(getattr(panel, 'auto_track_check', None), 'isChecked', None)
    if callable(checked) and not checked():
        return False
    state = state if isinstance(state, dict) else {}
    title = str(state.get('title') or '').strip()
    artist = str(state.get('artist') or '').strip()
    label = 'track=%s | rev=%d' % (str(track_id or '-')[:48], int(revision or 0))
    loaded_song = ''
    try:
        loaded_song = str(getattr(panel, '_loaded_song', '') or '').strip()
    except Exception:
        loaded_song = ''
    _evict_auto_lyric_cache_for_track(panel, title, artist, track_id)
    refetched = False
    if loaded_song and (not title or _splayer_title_match(loaded_song, title)):
        refetch = getattr(panel, '_refetch_loaded_track_for_mode_switch', None)
        if callable(refetch):
            try:
                refetched = refetch('splayer-lyric-updated') is not False
            except Exception as exc:
                refetched = False
                log('SPlayer歌词自动刷新失败', detail=label, exc=exc)
        if refetched:
            log('SPlayer歌词就绪已自动上屏',
                detail=label + ' | mode=refetch | song=%s' % loaded_song[:48])
            return True
    # 核心修复：导入歌曲最初无词时 ``_loaded_song`` 为空，_request_auto_track 才是
    # 真正能完成「选词 -> 上屏」的入口。先清掉上一次失败节流，再重新点歌。
    for attr, value in (('_auto_failed_track_key', ''),
                        ('_auto_failed_until', 0.0),
                        ('_auto_target_key', '')):
        try:
            setattr(panel, attr, value)
        except Exception:
            pass
    request_auto = getattr(panel, '_request_auto_track', None)
    if not callable(request_auto) or not title:
        log('SPlayer歌词就绪但暂无可用自动上屏入口',
            detail=label + ' | song=%s' % (loaded_song or '-'))
        return False
    try:
        request_auto(title, artist)
    except Exception as exc:
        log('SPlayer歌词就绪自动上屏失败', detail=label, exc=exc)
        return False
    log('SPlayer歌词就绪已自动上屏',
        detail=label + ' | mode=auto | song=%s | artist=%s'
               % (title[:48], artist[:32] or '-'))
    return True


_SPLAYER_AI_REVIEWS = {
    'lock': threading.RLock(), 'path': None, 'rows': None,
    'revision': 0, 'pending_popup_id': None,
}


def _splayer_ai_command_context():
    with _SPLAYER['lock']:
        bridge = _SPLAYER.get('bridge')
    if bridge is None:
        return None, {'title': '', 'artist': ''}
    with bridge._lock:
        return bridge._status_server, {'title': bridge._title if bridge._online else '',
                                       'artist': bridge._artist if bridge._online else ''}


def splayer_ai_current_track():
    return _splayer_ai_command_context()[1]


def splayer_request_ai_command(action, force_refresh=True):
    if action not in ('generate_review', 'translate_lyric'):
        return {'ok': False, 'message': '不支持的 AI 请求。'}
    endpoint, _ = _splayer_ai_command_context()
    if endpoint is None:
        return {'ok': False, 'message': '提词器直连未开启。请先启用 SPlayer-Next 直连。'}
    return endpoint.request_ai_command(action, force_refresh)


def splayer_ai_command_status():
    endpoint, track = _splayer_ai_command_context()
    state = endpoint.ai_command_status() if endpoint else {'online': False, 'revision': 0, 'command': None}
    return dict(state, track=track)


_SPLAYER_WORKBENCH_BG_EXTENSIONS = ('.png', '.jpg', '.jpeg', '.webp', '.bmp')
_SPLAYER_WORKBENCH_BG_LIMIT = 25 * 1024 * 1024


def _splayer_workbench_root():
    local = os.environ.get('LOCALAPPDATA')
    return os.path.join(local, 'LimbusLyric') if local else _config_root()


def _splayer_workbench_number(value, minimum, maximum, default):
    return max(minimum, min(maximum, value)) if type(value) is int else default


def _splayer_workbench_bg_settings(raw):
    mode = raw.get('bg_mode')
    return {'bg_mode': mode if mode in ('follow_panel', 'custom', 'none') else 'follow_panel',
            'bg_path': raw.get('bg_path') if isinstance(raw.get('bg_path'), str) else '',
            'bg_strength': _splayer_workbench_number(raw.get('bg_strength'), 5, 100, None),
            'bg_blur': _splayer_workbench_number(raw.get('bg_blur'), 0, 100, None),
            'card_opacity': _splayer_workbench_number(raw.get('card_opacity'), 55, 95, 82)}


def splayer_ai_workbench_background(cfg):
    mode = cfg.get('bg_mode', 'follow_panel')
    root = _splayer_workbench_root()
    panel, path = {}, ''
    if mode == 'follow_panel':
        data = _read_json(os.path.join(root, 'lyric_config.json'), {})
        if isinstance(data, dict) and isinstance(data.get('settings'), dict):
            panel = data['settings']
        value = panel.get('background_path')
        if panel.get('background_enabled') is True and isinstance(value, str) and value.strip():
            path = os.path.normpath(os.path.join(root, os.path.expandvars(os.path.expanduser(value))))
    elif mode == 'custom':
        value = cfg.get('bg_path')
        directory = os.path.join(root, 'backgrounds')
        if value in (os.path.join(directory, 'ai_workbench_bg' + ext) for ext in _SPLAYER_WORKBENCH_BG_EXTENSIONS):
            path = value
    return {
        'path': path,
        'strength': _splayer_workbench_number(cfg.get('bg_strength'), 5, 100,
                        _splayer_workbench_number(panel.get('background_strength'), 5, 100, 72)),
        'blur': _splayer_workbench_number(cfg.get('bg_blur'), 0, 100,
                        _splayer_workbench_number(panel.get('background_blur'), 0, 100, 22)),
        'opacity': _splayer_workbench_number(cfg.get('card_opacity'), 55, 95, 82),
    }


def _splayer_workbench_image(reader, q):
    Qt, Gui = q['Qt'], q['QtGui']
    size = reader.size()
    if size.isEmpty() or size.width() * size.height() > 48_000_000:
        return Gui.QImage()
    if max(size.width(), size.height()) > 1800:
        scaled = size.scaled(1800, 1800, Qt.KeepAspectRatio)
        reader.setScaledSize(q['QtCore'].QSize(max(1, scaled.width()), max(1, scaled.height())))
    reader.setAutoTransform(True)
    return reader.read()


def _splayer_workbench_frame(image, size, blur, q):
    Qt, Gui = q['Qt'], q['QtGui']
    if image.isNull() or min(size) <= 0:
        return Gui.QImage()
    width, height = size
    if max(size) > 4096:
        ratio = 4096 / max(size)
        width, height = max(1, round(width * ratio)), max(1, round(height * ratio))
    source_width, source_height = image.width(), image.height()
    crop_width = min(source_width, max(1, round(source_height * width / height)))
    crop_height = min(source_height, max(1, round(source_width * height / width)))
    cropped = image.copy((source_width - crop_width) // 2, (source_height - crop_height) // 2,
                         crop_width, crop_height)
    if blur:
        divisor = 1 + blur / 5
        cropped = cropped.scaled(max(1, round(min(crop_width, width) / divisor)),
                                 max(1, round(min(crop_height, height) / divisor)),
                                 Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return cropped.scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def _splayer_load_workbench_frame(cfg, size, cache, q):
    import stat

    settings = splayer_ai_workbench_background(cfg)
    path = settings['path']
    try:
        info = os.stat(path) if path else None
        key = (path, info.st_mtime_ns, info.st_size) if info and stat.S_ISREG(info.st_mode) else None
    except (OSError, ValueError):
        key = None
    Gui = q['QtGui']
    if 'source' not in cache or key != cache['source']:
        image = _splayer_workbench_image(Gui.QImageReader(path), q) if key else Gui.QImage()
        cache.update(source=key, image=image, render_key=None)
    render_key = (key, size, settings['blur'])
    if render_key != cache['render_key']:
        cache.update(render_key=render_key, frame=_splayer_workbench_frame(cache['image'], size, settings['blur'], q))
    return settings, key, cache['frame']


def splayer_import_ai_workbench_background(source, q):
    extension = os.path.splitext(os.fspath(source))[1].lower()
    if extension not in _SPLAYER_WORKBENCH_BG_EXTENSIONS:
        raise ValueError('请选择 PNG、JPG、WebP 或 BMP 图片。')
    with open(source, 'rb') as stream:
        data = stream.read(_SPLAYER_WORKBENCH_BG_LIMIT + 1)
    if len(data) > _SPLAYER_WORKBENCH_BG_LIMIT:
        raise ValueError('背景图不能超过 25 MB。')
    Core, Gui = q['QtCore'], q['QtGui']
    buffer = Core.QBuffer()
    buffer.setData(data)
    buffer.open(Core.QIODevice.ReadOnly)
    reader = Gui.QImageReader(buffer)
    reader.setDecideFormatFromContent(True)
    if bytes(reader.format()) not in (b'png', b'jpeg', b'webp', b'bmp') or _splayer_workbench_image(reader, q).isNull():
        raise ValueError('无法读取这张背景图。')
    directory = os.path.join(_splayer_workbench_root(), 'backgrounds')
    os.makedirs(directory, exist_ok=True)
    destination = os.path.join(directory, 'ai_workbench_bg' + extension)
    _splayer_ai_atomic_write(destination, data)
    save_ext_settings({'splayer_ai_review': {'bg_mode': 'custom', 'bg_path': destination}})
    for old_ext in _SPLAYER_WORKBENCH_BG_EXTENSIONS:
        if old_ext == extension:
            continue
        old = os.path.join(directory, 'ai_workbench_bg' + old_ext)
        try:
            os.unlink(old)
        except FileNotFoundError:
            pass
        except OSError as exc:
            log('清理旧AI工作台背景图失败', exc=exc)
    return destination


def _splayer_workbench_action_bar(q, caption):
    Qt, Widgets = q['Qt'], q['QtWidgets']
    bar = Widgets.QVBoxLayout()
    row = Widgets.QHBoxLayout()
    button = Widgets.QPushButton(caption)
    button.setObjectName('workbenchPrimary')
    track = Widgets.QLabel()
    track.setObjectName('workbenchTrack')
    track.setTextFormat(Qt.PlainText)
    track.setWordWrap(True)
    row.addWidget(button)
    row.addWidget(track, 1)
    bar.addLayout(row)
    status = Widgets.QLabel()
    status.setObjectName('workbenchStatus')
    status.setTextFormat(Qt.PlainText)
    status.setWordWrap(True)
    bar.addWidget(status)
    return bar, (button, track, status)


def splayer_ai_reviews_path():
    return os.path.join(_config_root(), 'ai_reviews.json')


def splayer_ai_review_cfg():
    with _SETTINGS_LOCK:
        raw = _load_raw_settings(peek=True).get('splayer_ai_review')
        raw = dict(raw) if isinstance(raw, dict) else {}
    cfg = {key: raw.get(key) if type(raw.get(key)) is bool else True
           for key in ('auto_popup', 'always_on_top', 'desktop_badge')}
    size = raw.get('font_size')
    cfg['font_size'] = min(22, max(12, size)) if type(size) is int else 15
    for key, length in (('geometry', 4), ('badge_pos', 2)):
        value = raw.get(key)
        cfg[key] = (list(value) if isinstance(value, (tuple, list)) and len(value) == length
                    and all(type(item) is int and abs(item) <= 65536 for item in value) else None)
    if cfg['geometry'] and min(cfg['geometry'][2:]) <= 0:
        cfg['geometry'] = None
    cfg.update(_splayer_workbench_bg_settings(raw))
    return cfg


def _splayer_ai_review_text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ''


def _splayer_ai_review_time(value, default):
    return value if type(value) is int and 0 < value <= 253402300799999 else default


def _splayer_ai_review_content_is_valid(payload):
    return isinstance(payload, dict) and all(
        isinstance(payload.get(key), str) and len(payload[key]) <= limit and payload[key].strip()
        for key, limit in (('title', 512), ('review', 20000))
    )


def _splayer_ai_review_rows(*, reread=False):
    """Read or reuse the history with the review lock held."""
    state = _SPLAYER_AI_REVIEWS
    path = splayer_ai_reviews_path()
    if not reread and state['rows'] is not None and state['path'] == path:
        return state['rows']
    rows = []
    try:
        with open(path, encoding='utf-8') as fh:
            saved = json.load(fh)
        if not isinstance(saved, list):
            raise ValueError('expected a review list')
        ids = set()
        for row in saved:
            if not _splayer_ai_review_content_is_valid(row):
                raise ValueError('invalid review record')
            record_id = row.get('id')
            if not isinstance(record_id, str) or len(record_id) > 128 or not record_id.strip():
                raise ValueError('invalid review ID')
            record_id = record_id.strip()
            if record_id in ids:
                raise ValueError('duplicate review ID')
            ids.add(record_id)
            created = _splayer_ai_review_time(row.get('created_at'), 0)
            rows.append({
                'id': record_id, 'track_key': _splayer_ai_review_text(row.get('track_key'), 2048),
                'title': row['title'].strip(), 'artist': _splayer_ai_review_text(row.get('artist'), 512),
                'album': _splayer_ai_review_text(row.get('album'), 512), 'review': row['review'].strip(),
                'model': _splayer_ai_review_text(row.get('model'), 512), 'created_at': created,
                'updated_at': _splayer_ai_review_time(row.get('updated_at'), created),
            })
    except FileNotFoundError:
        pass
    except (OSError, ValueError, RecursionError) as exc:
        if state['path'] != path or state['rows'] is not None:
            log('读取AI乐评历史失败', exc=exc)
        if state['path'] != path:
            state['pending_popup_id'] = None
        state.update(path=path, rows=None)
        return None
    rows.sort(key=lambda row: row['updated_at'], reverse=True)
    rows = rows[:500]
    if state['path'] is not None and (state['path'] != path or state['rows'] != rows):
        state['revision'] += 1
    if state['path'] != path:
        state['pending_popup_id'] = None
    state.update(path=path, rows=rows)
    return rows


def splayer_ai_reviews_list(query=''):
    term = str(query or '').strip().casefold()
    with _SPLAYER_AI_REVIEWS['lock']:
        return [dict(row) for row in (_splayer_ai_review_rows() or ())
                if not term or any(term in row[key].casefold() for key in ('title', 'artist', 'album', 'review'))]


def _splayer_ai_review_commit(rows, popup_id=None, *, path=None):
    """Publish an update only after the atomic disk write has succeeded."""
    state = _SPLAYER_AI_REVIEWS
    path = state['path'] if path is None else path
    try:
        _write_json_atomic(path, rows)
    except Exception as exc:
        log('写入AI乐评历史失败', exc=exc)
        return {'ok': False, 'reason': 'review-storage-failed'}
    pending_id = popup_id or state['pending_popup_id']
    state.update(path=path, rows=rows, revision=state['revision'] + 1,
                 pending_popup_id=pending_id if any(row['id'] == pending_id for row in rows) else None)
    return {'ok': True, 'revision': state['revision'], 'count': len(rows)}


def splayer_ai_review_add(payload, *, before_commit=None):
    if not _splayer_ai_review_content_is_valid(payload):
        return {'ok': False, 'reason': 'invalid-review-payload'}
    track_key = _splayer_ai_review_text(payload.get('trackKey'), 2048)
    track = payload.get('track')
    source = _splayer_ai_review_text(track.get('source'), 64) if isinstance(track, dict) else ''
    if source and track_key.startswith('id:'):
        track_key = ('src:' + source.casefold() + '|' + track_key)[:2048]
    title = payload['title'].strip()
    artist = _splayer_ai_review_text(payload.get('artist'), 512)
    producer, sequence = payload.get('reviewProducer'), payload.get('reviewSequence')
    versioned = producer is not None or sequence is not None
    if versioned and (not track_key or not isinstance(producer, str) or not re.fullmatch(r'[a-f0-9]{32}', producer)
                      or type(sequence) is not int or not 0 < sequence <= 2**53 - 1):
        return {'ok': False, 'reason': 'invalid-review-payload'}
    with _SPLAYER_AI_REVIEWS['lock']:
        rows = _splayer_ai_review_rows(reread=True)
        if rows is None:
            return {'ok': False, 'reason': 'review-store-corrupt'}
        order = _SPLAYER_AI_REVIEWS.setdefault('order', {})
        order_key = (_SPLAYER_AI_REVIEWS['path'], track_key, producer)
        if versioned and sequence < order.get(order_key, 0):
            return {'ok': False, 'reason': 'stale-ai-review'}
        if track_key:
            previous = next((row for row in rows if row['track_key'] == track_key), None)
        else:
            pair = (title.casefold(), artist.casefold())
            previous = next((row for row in rows
                             if (row['title'].casefold(), row['artist'].casefold()) == pair), None)
        now = int(time.time() * 1000)
        record = {
            'id': previous['id'] if previous else uuid.uuid4().hex,
            'track_key': track_key or (previous['track_key'] if previous else ''),
            'title': title, 'artist': artist,
            'album': _splayer_ai_review_text(payload.get('album'), 512),
            'review': payload['review'].strip(), 'model': _splayer_ai_review_text(payload.get('model'), 512),
            'created_at': previous['created_at'] if previous else _splayer_ai_review_time(payload.get('createdAt'), now),
            'updated_at': max(now, rows[0]['updated_at']) if rows else now,
        }
        top = [record] + [row for row in rows if row is not previous]
        if before_commit is not None:
            before_commit()
        result = _splayer_ai_review_commit(top[:500], record['id'] if payload.get('autoShow', True) is True else None)
        if result['ok'] and versioned:
            order.pop(order_key, None)
            order[order_key] = sequence
            if len(order) > 500:
                del order[next(iter(order))]
        if result['ok']:
            result['record'] = dict(record)
        return result


def splayer_ai_review_delete(review_id):
    with _SPLAYER_AI_REVIEWS['lock']:
        rows = _splayer_ai_review_rows(reread=True)
        if rows is None:
            return {'ok': False, 'reason': 'review-store-corrupt'}
        retained = [row for row in rows if row['id'] != review_id]
        if len(retained) == len(rows):
            return {'ok': False, 'reason': 'review-not-found'}
        return _splayer_ai_review_commit(retained)


def splayer_ai_reviews_clear():
    with _SPLAYER_AI_REVIEWS['lock']:
        return _splayer_ai_review_commit([], path=splayer_ai_reviews_path())


_SPLAYER_TOPMOST_FLAGS = 0x0001 | 0x0002 | 0x0010 | 0x0200  # NOSIZE, NOMOVE, NOACTIVATE, NOOWNERZORDER
_SPLAYER_TOPMOST_COOLDOWN = {}
_SPLAYER_TOPMOST_SKIP_CLASSES = {
    '#32768', 'tooltips_class32', 'msctfime ui', 'ime', 'cicerouiwndframe',
    'shell_traywnd', 'shell_secondarytraywnd', 'notifyiconoverflowwindow',
    'toplevelwindowforoverflowxamlisland', 'xamlexplorerhostislandwindow_wasdk',
    'xaml_windowedpopupclass', 'windows.ui.core.corewindow', 'tasklistthumbnailwnd',
    'multitaskingviewframe', 'foregroundstaging', 'livepreview', 'progman', 'workerw',
    'thumbnaildevicehelperwnd', 'edgeuiinputtopwndclass', 'nativehwndhost', 'cortanaui',
}


def _splayer_ai_windows_app(q=None):
    if os.name != 'nt':
        return None
    try:
        app = (q if q is not None else _qt())['QtWidgets'].QApplication.instance()
        if app is not None and app.platformName().lower() == 'windows':
            return app
    except Exception:
        pass
    return None


@functools.lru_cache(maxsize=1)
def _splayer_ai_load_win32():
    if os.name != 'nt':
        return None
    try:
        import ctypes
        from ctypes import wintypes as w
        from types import SimpleNamespace

        def bind(dll, name, args, result):
            function = getattr(dll, name)
            function.argtypes = args
            function.restype = result
            return function

        user = ctypes.WinDLL('user32', use_last_error=True)
        style_args = (w.HWND, ctypes.c_int)
        try:
            get_style = bind(user, 'GetWindowLongPtrW', style_args, ctypes.c_ssize_t)
        except AttributeError:  # GetWindowLongPtrW is an alias on 32-bit Windows.
            get_style = bind(user, 'GetWindowLongW', style_args, w.LONG)
        api = SimpleNamespace(
            is_window=bind(user, 'IsWindow', (w.HWND,), w.BOOL),
            visible=bind(user, 'IsWindowVisible', (w.HWND,), w.BOOL),
            iconic=bind(user, 'IsIconic', (w.HWND,), w.BOOL),
            get_style=get_style,
            get_window=bind(user, 'GetWindow', (w.HWND, w.UINT), w.HWND),
            get_ancestor=bind(user, 'GetAncestor', (w.HWND, w.UINT), w.HWND),
            get_pid=bind(user, 'GetWindowThreadProcessId', (w.HWND, ctypes.POINTER(w.DWORD)), w.DWORD),
            get_rect=bind(user, 'GetWindowRect', (w.HWND, ctypes.POINTER(w.RECT)), w.BOOL),
            get_class=bind(user, 'GetClassNameW', (w.HWND, w.LPWSTR, ctypes.c_int), ctypes.c_int),
            set_pos=bind(user, 'SetWindowPos', (w.HWND, w.HWND, ctypes.c_int, ctypes.c_int,
                                               ctypes.c_int, ctypes.c_int, w.UINT), w.BOOL),
            dwm_get=None, dwm_set=None,
        )
        try:
            dwm = ctypes.WinDLL('dwmapi', use_last_error=True)
            args = (w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD)
            api.dwm_get = bind(dwm, 'DwmGetWindowAttribute', args, w.LONG)
            api.dwm_set = bind(dwm, 'DwmSetWindowAttribute', args, w.LONG)
        except (OSError, AttributeError):
            pass
        return api
    except Exception:
        return None


def _splayer_ai_topmost_hwnd(window):
    try:
        if window is not None and window.isVisible() and not window.isMinimized():
            return max(0, int(window.winId()))
    except Exception:
        pass
    return 0


def _splayer_ai_set_topmost(window):
    """Promote a visible native window without activating or moving it."""
    try:
        if _splayer_ai_windows_app() is None:
            return False
        hwnd = _splayer_ai_topmost_hwnd(window)
        api = _splayer_ai_load_win32() if hwnd else None
        return bool(api and api.is_window(hwnd) and api.set_pos(hwnd, -1, 0, 0, 0, 0, _SPLAYER_TOPMOST_FLAGS))
    except Exception:
        return False


def _splayer_ai_needs_topmost(hwnd, own_pid):
    """Check the actual z-order, ignoring transient UI and our other windows."""
    try:
        if hwnd <= 0 or _splayer_ai_windows_app() is None:
            return False
        api = _splayer_ai_load_win32()
        if api is None or not api.is_window(hwnd):
            return False
        if not (api.get_style(hwnd, -20) & 0x00000008):  # GWL_EXSTYLE, WS_EX_TOPMOST
            return True
        import ctypes
        from ctypes import wintypes as w

        own_rect = w.RECT()
        if (not api.get_rect(hwnd, ctypes.byref(own_rect)) or own_rect.right <= own_rect.left
                or own_rect.bottom <= own_rect.top):
            return False
        previous = hwnd
        visited = {hwnd}
        pid, rect = w.DWORD(), w.RECT()
        class_name = ctypes.create_unicode_buffer(256)
        cloaked = w.DWORD()
        for _ in range(128):
            previous = api.get_window(previous, 3)  # GW_HWNDPREV
            if not previous or previous in visited:
                break
            visited.add(previous)
            if not api.visible(previous) or api.iconic(previous) or api.get_ancestor(previous, 2) != previous:
                continue
            if api.get_style(previous, -20) & 0x00000008:
                continue  # Never compete with another topmost window.
            pid.value = 0
            if not api.get_pid(previous, ctypes.byref(pid)) or not pid.value or pid.value == own_pid:
                continue
            if not api.get_rect(previous, ctypes.byref(rect)) or rect.right <= rect.left or rect.bottom <= rect.top:
                continue
            if (rect.right <= own_rect.left or rect.left >= own_rect.right
                    or rect.bottom <= own_rect.top or rect.top >= own_rect.bottom):
                continue
            if api.get_class(previous, class_name, len(class_name)) and class_name.value.casefold() in _SPLAYER_TOPMOST_SKIP_CLASSES:
                continue
            if api.dwm_get is not None:
                cloaked.value = 0
                if api.dwm_get(previous, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
                    continue
            return True
    except Exception:
        pass
    return False


def _splayer_ai_reassert_topmost(app, windows):
    if app is None:
        return False
    try:
        if app.activePopupWidget() is not None or app.activeModalWidget() is not None:
            return False
    except Exception:
        return False
    raised = False
    for window in windows:
        hwnd = _splayer_ai_topmost_hwnd(window)
        if not hwnd:
            continue
        now = time.monotonic()
        last = _SPLAYER_TOPMOST_COOLDOWN.get(hwnd)
        if last is not None and now - last < 3.0:
            continue
        if not _splayer_ai_needs_topmost(hwnd, os.getpid()):
            continue
        # H85 and the workbench share this gate. Reserve before entering Win32,
        # since SetWindowPos can synchronously dispatch another window event.
        if len(_SPLAYER_TOPMOST_COOLDOWN) >= 64:
            for handle, stamp in tuple(_SPLAYER_TOPMOST_COOLDOWN.items()):
                if now - stamp >= 3.0:
                    _SPLAYER_TOPMOST_COOLDOWN.pop(handle, None)
        _SPLAYER_TOPMOST_COOLDOWN[hwnd] = now
        raised = _splayer_ai_set_topmost(window) or raised
    return raised


def _splayer_ai_dark_title_bar(window):
    try:
        if _splayer_ai_windows_app() is None:
            return False
        hwnd = _splayer_ai_topmost_hwnd(window)
        api = _splayer_ai_load_win32() if hwnd else None
        if not api or api.dwm_set is None or not api.is_window(hwnd):
            return False
        import ctypes

        value = ctypes.c_int(1)
        return any(api.dwm_set(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0
                   for attribute in (20, 19))
    except Exception:
        return False


def _patch_splayer_h85_topmost(module_globals):
    original = module_globals.get('_h85_set_topmost')
    if not callable(original) or getattr(original, '_ext_splayer_topmost', False):
        return

    @functools.wraps(original)
    def guarded(window, reason='periodic'):
        return _splayer_ai_reassert_topmost(_splayer_ai_windows_app(), (window,))

    guarded._ext_splayer_topmost = True
    module_globals['_h85_set_topmost'] = guarded


def _is_splayer_process_name(name):
    return str(name or '').strip().lower().startswith('splayer')


def _install_splayer_uia_guard(module_globals):
    reader = module_globals.get('AsyncPlayerUiPositionReader')
    if reader is None:
        return

    def wrap(original, progress_wake):
        if progress_wake:
            @functools.wraps(original)
            def guarded(self, *args, **kwargs):
                if _is_splayer_process_name(getattr(self, '_process_name', '')) and _splayer_enabled_fast():
                    return False
                return original(self, *args, **kwargs)
        else:
            @functools.wraps(original)
            def guarded(self, process_name, *args, **kwargs):
                if _is_splayer_process_name(process_name) and _splayer_enabled_fast():
                    return None
                return original(self, process_name, *args, **kwargs)
        guarded._ext_splayer_uia_guard = True
        return guarded

    for name in ('start', '_start_accessibility_wake', 'request_progress_clock_wake'):
        original = getattr(reader, name, None)
        if callable(original) and not getattr(original, '_ext_splayer_uia_guard', False):
            setattr(reader, name, wrap(original, name == 'request_progress_clock_wake'))


_SPlayerAiReviewWindow = None
_SPlayerAiReviewBadge = None


def _splayer_ai_review_qt():
    try:
        q = _qt()
        app = q['QtWidgets'].QApplication.instance()
        if app is not None and q['QtCore'].QThread.currentThread() == app.thread():
            return q
    except Exception:
        pass
    return None


def _splayer_ai_review_time_label(row):
    try:
        stamp = row['updated_at']
        return time.strftime('%Y-%m-%d %H:%M', time.localtime(stamp / 1000)) if stamp else ''
    except (ValueError, OverflowError, OSError):
        return ''


def _splayer_ai_review_widget_types(q):
    """Define the desktop widgets only when a Qt application is running."""
    global _SPlayerAiReviewWindow, _SPlayerAiReviewBadge
    if _SPlayerAiReviewWindow is not None:
        return _SPlayerAiReviewWindow, _SPlayerAiReviewBadge
    import html
    Qt, Core, Gui, Widgets = q['Qt'], q['QtCore'], q['QtGui'], q['QtWidgets']

    def screen_area(point=None):
        app = Widgets.QApplication.instance()
        screen = app.screenAt(point) if point is not None else None
        screen = screen or app.primaryScreen()
        return screen.availableGeometry() if screen is not None else Core.QRect(0, 0, 1280, 800)

    def fit_point(x, y, width, height, area):
        return Core.QPoint(max(area.x(), min(x, area.right() - width + 1)),
                           max(area.y(), min(y, area.bottom() - height + 1)))

    class _SPlayerAiReviewWindow(Widgets.QWidget):
        def __init__(self, controller):
            cfg = controller.cfg
            flags = Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint
            if cfg['always_on_top']:
                flags |= Qt.WindowStaysOnTopHint
            super().__init__(None, flags)
            self.setAttribute(Qt.WA_DeleteOnClose, False)
            self.controller = controller
            self.rows = {}
            self.selected = None
            self.setObjectName('splayerAiReviewWindow')
            self.setWindowTitle('AI 乐评')
            desktop_layout = Widgets.QVBoxLayout(self)
            desktop_layout.setContentsMargins(14, 14, 14, 14)
            desktop_layout.setSpacing(10)
            self._setup_workbench(desktop_layout)
            review_page = Widgets.QWidget()
            self.tabs.addWidget(review_page)
            layout = Widgets.QVBoxLayout(review_page)
            layout.setContentsMargins(5, 6, 5, 5)
            control_card = Widgets.QFrame()
            control_card.setObjectName('workbenchControls')
            controls = Widgets.QVBoxLayout(control_card)
            controls.setContentsMargins(10, 8, 10, 8)
            controls.setSpacing(5)
            bar, self.review_command_controls = _splayer_workbench_action_bar(q, '立即生成当前歌曲乐评')
            self.review_command_controls[0].clicked.connect(lambda: self._request_command('generate_review'))
            controls.addLayout(bar)
            toolbar = Widgets.QHBoxLayout()
            self.on_top = Widgets.QCheckBox('总是置顶')
            self.auto_popup = Widgets.QCheckBox('新评价自动弹出')
            self.desktop_badge = Widgets.QCheckBox('桌面悬浮入口')
            self.on_top.setChecked(cfg['always_on_top'])
            self.auto_popup.setChecked(cfg['auto_popup'])
            self.desktop_badge.setChecked(cfg['desktop_badge'])
            self.on_top.toggled.connect(self._set_on_top)
            self.auto_popup.toggled.connect(lambda checked: controller.save(auto_popup=checked))
            self.desktop_badge.toggled.connect(controller.set_badge_visible)
            for control in (self.on_top, self.auto_popup, self.desktop_badge):
                toolbar.addWidget(control)
            toolbar.addStretch()
            for label, delta in (('A-', -1), ('A+', 1)):
                button = Widgets.QPushButton(label)
                button.clicked.connect(lambda _checked=False, delta=delta: self._change_font(delta))
                toolbar.addWidget(button)
            controls.addLayout(toolbar)
            layout.addWidget(control_card)

            splitter = Widgets.QSplitter(Qt.Horizontal)
            left, right = Widgets.QFrame(), Widgets.QFrame()
            left.setObjectName('historyCard')
            right.setObjectName('readingCard')
            splitter.addWidget(left)
            splitter.addWidget(right)
            splitter.setChildrenCollapsible(False)
            splitter.setStretchFactor(0, 0)
            splitter.setStretchFactor(1, 1)
            splitter.setSizes([290, 590])
            layout.addWidget(splitter, 1)
            history = Widgets.QVBoxLayout(left)
            history.setContentsMargins(12, 12, 12, 12)
            self.search = Widgets.QLineEdit()
            self.search.setPlaceholderText('搜索歌名 / 歌手 / 乐评内容...')
            self.search.textChanged.connect(lambda _query: self.refresh())
            self.count_label = Widgets.QLabel()
            self.count_label.setObjectName('reviewCount')
            self.history = Widgets.QListWidget()
            self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.history.setTextElideMode(Qt.ElideRight)
            self.history.currentItemChanged.connect(self._select)
            self.delete_button = Widgets.QPushButton('删除此条')
            self.clear_button = Widgets.QPushButton('清空历史')
            self.delete_button.clicked.connect(self._delete)
            self.clear_button.clicked.connect(self._clear)
            actions = Widgets.QHBoxLayout()
            actions.addWidget(self.delete_button)
            actions.addWidget(self.clear_button)
            for widget in (self.search, self.count_label, self.history):
                history.addWidget(widget)
            history.addLayout(actions)

            reading = Widgets.QVBoxLayout(right)
            reading.setContentsMargins(14, 12, 14, 12)
            self.title = Widgets.QLabel()
            self.title.setTextFormat(Qt.PlainText)
            self.title.setWordWrap(True)
            self.title.setObjectName('reviewTitle')
            self.meta = Widgets.QLabel()
            self.meta.setTextFormat(Qt.PlainText)
            self.meta.setWordWrap(True)
            self.meta.setObjectName('reviewMeta')
            self.body = Widgets.QTextBrowser()
            self.body.setReadOnly(True)
            self.body.setOpenLinks(False)
            self.body.setOpenExternalLinks(False)
            self.body.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            self.copy_button = Widgets.QPushButton('复制乐评')
            self.copy_button.clicked.connect(self._copy)
            hide_button = Widgets.QPushButton('关闭隐藏')
            hide_button.clicked.connect(self.close)
            footer = Widgets.QHBoxLayout()
            footer.addStretch()
            footer.addWidget(self.copy_button)
            footer.addWidget(hide_button)
            reading.addWidget(self.title)
            reading.addWidget(self.meta)
            reading.addWidget(self.body, 1)
            reading.addLayout(footer)

            self.ai_lyrics_tab = _splayer_ai_lyrics_tab(q)
            self.tabs.addWidget(self.ai_lyrics_tab)
            self.ai_lyrics_tab.command_controls[0].clicked.connect(lambda: self._request_command('translate_lyric'))
            self.tabs.currentChanged.connect(
                lambda index: self.ai_lyrics_tab.refresh(force=True) if index == 1 else None)

            self.geometry_timer = Core.QTimer(self)
            self.geometry_timer.setSingleShot(True)
            self.geometry_timer.setInterval(300)
            self.geometry_timer.timeout.connect(self.save_geometry)
            saved = cfg['geometry']
            area = screen_area(Core.QPoint(*saved[:2])) if saved else screen_area()
            self.setMinimumSize(min(780, area.width()), min(520, area.height()))
            width, height = saved[2:] if saved else (1040, 700)
            self.resize(min(width, area.width()), min(height, area.height()))
            x, y = saved[:2] if saved else (area.center().x() - self.width() // 2,
                                            area.center().y() - self.height() // 2)
            self.move(fit_point(x, y, self.width(), self.height(), area))
            self._display(None)

        def _setup_workbench(self, layout):
            class WorkbenchPages(Widgets.QStackedWidget):
                labels = ('AI 乐评', 'AI 双语歌词')

                def tabText(self, index):
                    return self.labels[index] if 0 <= index < self.count() else ''

            self.tabs = WorkbenchPages(self)
            self._bg_pixmap = Gui.QPixmap()
            self._bg_frame = self._bg_source_key = None
            opacity = _splayer_workbench_number(self.controller.cfg.get('card_opacity'), 55, 95, 82)
            self._bg_settings = {'strength': 72, 'blur': 22, 'opacity': opacity}
            self._bg_jobs = {'lock': threading.Lock(), 'running': False, 'result': None, 'cache': {}}
            self._bg_generation = 0
            self._bg_signature = None
            self._bg_due = False
            self._bg_import = None
            self._bg_checked_at = float('-inf')
            self._command_shown = None
            self._command_error = None

            navigation = Widgets.QFrame()
            navigation.setObjectName('workbenchNav')
            nav = Widgets.QHBoxLayout(navigation)
            nav.setContentsMargins(9, 6, 9, 6)
            self.page_buttons = Widgets.QButtonGroup(self)
            for index, name in enumerate(self.tabs.labels):
                button = Widgets.QPushButton(name)
                button.setObjectName('workbenchSegment')
                button.setCheckable(True)
                button.clicked.connect(lambda _checked=False, i=index: self.tabs.setCurrentIndex(i))
                self.page_buttons.addButton(button, index)
                nav.addWidget(button)
            self.page_buttons.button(0).setChecked(True)
            self.tabs.currentChanged.connect(lambda index: self.page_buttons.button(index).setChecked(True)
                                             if index >= 0 else None)
            nav.addStretch()
            self.background_toggle = Widgets.QPushButton('背景')
            self.background_toggle.setCheckable(True)
            nav.addWidget(self.background_toggle)
            layout.addWidget(navigation)

            self.background_controls = Widgets.QFrame()
            self.background_controls.setObjectName('workbenchNav')
            controls = Widgets.QVBoxLayout(self.background_controls)
            controls.setContentsMargins(11, 8, 11, 8)
            modes = Widgets.QHBoxLayout()
            self.background_import = Widgets.QPushButton('导入背景图')
            self.background_import.clicked.connect(self._import_background)
            modes.addWidget(self.background_import)
            self.background_modes = {}
            for mode, label in (('follow_panel', '跟随提词器背景'), ('none', '纯色暗幕')):
                button = Widgets.QPushButton(label)
                button.setCheckable(True)
                button.clicked.connect(lambda _checked=False, choice=mode: self._set_background_mode(choice))
                modes.addWidget(button)
                self.background_modes[mode] = button
            modes.addStretch()
            controls.addLayout(modes)
            sliders = Widgets.QHBoxLayout()
            self.background_sliders = {}
            for key, label, lower, upper in (('bg_strength', '浓度', 5, 100),
                                              ('bg_blur', '虚化', 0, 100),
                                              ('card_opacity', '卡片遮罩', 55, 95)):
                slider = Widgets.QSlider(Qt.Horizontal)
                slider.setRange(lower, upper)
                slider.setMinimumWidth(48)
                slider.setAccessibleName(label)
                value = Widgets.QLabel()
                value.setMinimumWidth(28)
                slider.valueChanged.connect(lambda level, name=key: self._preview_background_level(name, level))
                self.background_sliders[key] = (slider, value)
                sliders.addWidget(Widgets.QLabel(label))
                sliders.addWidget(slider, 1)
                sliders.addWidget(value)
            controls.addLayout(sliders)
            layout.addWidget(self.background_controls)
            self.background_controls.hide()
            self.background_toggle.toggled.connect(self.background_controls.setVisible)
            self.background_timer = Core.QTimer(self)
            self.background_timer.setSingleShot(True)
            self.background_timer.setInterval(300)
            self.background_timer.timeout.connect(self._save_background_levels)
            self._bg_pending = {}
            layout.addWidget(self.tabs, 1)
            self._style_workbench(self._bg_settings['opacity'])
            self.background_refresh_timer = Core.QTimer(self)
            self.background_refresh_timer.setInterval(50)
            self.background_refresh_timer.timeout.connect(self._refresh_background)
            self.background_refresh_timer.start()
            self._refresh_background(force=True)

        def _set_background_mode(self, mode):
            if mode == 'follow_panel':
                self.background_timer.stop()
                self._bg_pending.clear()
                self.controller.save(bg_mode=mode, bg_strength=None, bg_blur=None,
                                     card_opacity=self._bg_settings['opacity'])
            else:
                self._save_background_levels()
                self.controller.save(bg_mode=mode)
            self._refresh_background(force=True)

        def _import_background(self):
            source, _ = Widgets.QFileDialog.getOpenFileName(
                self, '导入工作台背景图', '', '背景图 (*.png *.jpg *.jpeg *.webp *.bmp)')
            if source:
                self._start_background_import(source)

        def _start_background_import(self, source):
            if self._bg_import is not None:
                return
            self._save_background_levels()
            done, result = threading.Event(), []
            self._bg_import = done, result
            self.background_controls.setEnabled(False)

            def run():
                try:
                    result.append((splayer_import_ai_workbench_background(source, q), ''))
                except Exception as exc:
                    result.append(('', str(exc) or '无法导入背景图。'))
                finally:
                    done.set()

            try:
                threading.Thread(target=run, name='splayer-ai-background-import', daemon=True).start()
            except RuntimeError:
                result.append(('', '无法启动背景图导入。'))
                done.set()

        def _preview_background_level(self, name, value):
            setting = {'bg_strength': 'strength', 'bg_blur': 'blur', 'card_opacity': 'opacity'}[name]
            self._bg_pending[name] = value
            self._bg_settings[setting] = value
            self.background_sliders[name][1].setText('%d%%' % value)
            if name == 'card_opacity':
                self._style_workbench(value)
            self.background_timer.start()
            self.update()

        def _save_background_levels(self):
            self.background_timer.stop()
            if self._bg_pending:
                self.controller.save(**self._bg_pending)
                self._bg_pending.clear()

        def _refresh_background(self, force=False):
            if self._bg_import and self._bg_import[0].is_set():
                _, result = self._bg_import
                self._bg_import = None
                self.background_controls.setEnabled(True)
                path, error = result[0]
                if error:
                    Widgets.QMessageBox.warning(self, '导入背景图', error)
                else:
                    self.controller.cfg.update(bg_mode='custom', bg_path=path)
                    force = True

            cfg = {key: self.controller.cfg.get(key) for key in
                   ('bg_mode', 'bg_path', 'bg_strength', 'bg_blur', 'card_opacity')}
            cfg.update(self._bg_pending)
            size = self.width(), self.height()
            signature = (*cfg.values(), size)
            now = time.monotonic()
            if force or signature != self._bg_signature:
                self._bg_signature = signature
                self._bg_generation += 1
                self._bg_due = True
                if cfg['bg_mode'] == 'none':
                    self._bg_source_key = self._bg_frame = None
                    self._bg_pixmap = Gui.QPixmap()
                    self.update()
            elif self.isVisible() and now - self._bg_checked_at >= 2:
                self._bg_due = True
            jobs = self._bg_jobs
            with jobs['lock']:
                result, jobs['result'] = jobs['result'], None
                start = self._bg_due and not jobs['running']
                if start:
                    jobs['running'] = True
            if result and result[0] == self._bg_generation and result[1] is not None:
                self._apply_background_frame(*result[1])
            if not start:
                return
            self._bg_due = False
            self._bg_checked_at = now
            generation = self._bg_generation

            def run():
                ready = None
                try:
                    ready = _splayer_load_workbench_frame(cfg, size, jobs['cache'], q)
                except Exception as exc:
                    log('读取AI工作台背景失败', exc=exc)
                finally:
                    with jobs['lock']:
                        jobs.update(running=False, result=(generation, ready))

            try:
                threading.Thread(target=run, name='splayer-ai-background-frame', daemon=True).start()
            except RuntimeError:
                with jobs['lock']:
                    jobs['running'] = False

        def _apply_background_frame(self, settings, source_key, frame):
            image_changed = self._bg_frame is not frame
            changed = image_changed or settings != self._bg_settings
            if image_changed:
                self._bg_frame = frame
                self._bg_pixmap = Gui.QPixmap.fromImage(frame)
            self._bg_source_key = source_key
            if settings['opacity'] != self._bg_settings.get('opacity'):
                self._style_workbench(settings['opacity'])
            self._bg_settings = settings
            for key, setting in (('bg_strength', 'strength'), ('bg_blur', 'blur'), ('card_opacity', 'opacity')):
                slider, value = self.background_sliders[key]
                blocked = slider.blockSignals(True)
                slider.setValue(settings[setting])
                slider.blockSignals(blocked)
                value.setText('%d%%' % settings[setting])
            for mode, button in self.background_modes.items():
                button.setChecked(mode == self.controller.cfg['bg_mode'])
            if changed:
                self.update()

        def _style_workbench(self, opacity):
            self.setStyleSheet("""
                QWidget#splayerAiReviewWindow, QStackedWidget, QSplitter, QSplitter::handle,
                QWidget#qt_scrollarea_viewport { background: transparent; }
                QFrame#historyCard, QFrame#readingCard {
                    background: rgba(14, 18, 26, @opacity@); border-radius: 14px;
                    border: 1px solid rgba(255, 255, 255, 28); }
                QFrame#workbenchNav, QFrame#workbenchControls {
                    background: rgba(17, 22, 31, 190); border-radius: 12px;
                    border: 1px solid rgba(255, 255, 255, 32); }
                QLabel, QCheckBox { background: transparent; color: #eef3fa; }
                QLabel#reviewTitle { font-size: 27px; font-weight: 700; }
                QLabel#reviewCount, QLabel#workbenchStatus { color: #bacbe0; }
                QLabel#reviewMeta, QLabel#workbenchTrack { color: #d6e4f6;
                    background: rgba(72, 94, 120, 85); border-radius: 10px; padding: 4px 9px; }
                QCheckBox::indicator { width: 12px; height: 12px; border-radius: 5px;
                    border: 3px solid #506781; background: #17222f; }
                QCheckBox::indicator:checked {
                    border: 3px solid #243950;
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                        stop:0 #edf6ff, stop:0.38 #a6cef7, stop:1 #4e7ebb); }
                QCheckBox::indicator:hover { border-color: #91adcd; }
                QLineEdit, QListWidget, QTextBrowser { background: transparent; color: #eef3fa;
                    border: 1px solid rgba(171, 195, 225, 38); border-radius: 9px;
                    padding: 7px; selection-background-color: #48668b; }
                QListWidget::item { padding: 8px 6px; border-radius: 7px; }
                QListWidget::item:selected { background: #3a5579; color: #f6f9ff; }
                QPushButton { background: rgba(62, 81, 108, 160); color: #eef3fa;
                    border: 1px solid #536a88; border-radius: 9px; padding: 6px 10px; }
                QPushButton:hover { background: #495f80; }
                QPushButton:disabled { background: #253041; color: #9cabbe; }
                QPushButton:checked { background: #3c5478; border-color: #86afd9; }
                QPushButton#workbenchSegment { border-radius: 13px; padding: 6px 16px; }
                QPushButton#workbenchPrimary { font-weight: 700; padding: 8px 12px; color: #ffffff;
                    border: 1px solid #719bfb;
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #3b82f6, stop:1 #5b7cfa); }
                QPushButton#workbenchPrimary:hover { background: #4f8ff7; }
                QPushButton#workbenchPrimary:disabled { background: rgba(42, 49, 63, 176); color: #a7b8ce;
                    border-color: #4d637f; }
                QSlider::groove:horizontal { height: 4px; border-radius: 2px; background: #455a75; }
                QSlider::handle:horizontal { width: 12px; margin: -4px 0; border-radius: 6px; background: #a9cdee; }
                QScrollBar:vertical { width: 6px; background: transparent; }
                QScrollBar:horizontal { height: 6px; background: transparent; }
                QScrollBar::handle { background: rgba(108, 133, 165, 150); border-radius: 3px; }
                QScrollBar::handle:hover { background: #a9c6e8; }
                QScrollBar::handle:vertical { min-height: 24px; }
                QScrollBar::handle:horizontal { min-width: 24px; }
                QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; background: transparent; }
                QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
            """.replace('@opacity@', str(round(255 * opacity / 100))))

        def paintEvent(self, event):
            painter = Gui.QPainter(self)
            painter.fillRect(self.rect(), Gui.QColor('#131824'))
            if not self._bg_pixmap.isNull() and not self.size().isEmpty():
                painter.setRenderHint(Gui.QPainter.SmoothPixmapTransform, True)
                strength = self._bg_settings['strength']
                painter.setOpacity(strength / 100)
                painter.drawPixmap(self.rect(), self._bg_pixmap)
                painter.setOpacity(1)
                painter.fillRect(self.rect(), Gui.QColor(9, 14, 24, 154 - round(strength * .77)))
            edge = Gui.QLinearGradient(0, 0, self.width(), 0)
            edge.setColorAt(0, Gui.QColor(216, 162, 153, 170))
            edge.setColorAt(.58, Gui.QColor(118, 159, 214, 140))
            edge.setColorAt(1, Gui.QColor(118, 159, 214, 18))
            painter.fillRect(0, 0, self.width(), 2, Gui.QBrush(edge))
            painter.end()

        def showEvent(self, event):
            super().showEvent(event)
            _splayer_ai_dark_title_bar(self)
            if self.controller.cfg['always_on_top']:
                self.controller.schedule_topmost()

        def _request_command(self, action):
            result = splayer_request_ai_command(action)
            self._command_error = None if result['ok'] else (action, result['message'])
            self.refresh_command()

        def refresh_command(self):
            self._refresh_background()
            state = splayer_ai_command_status()
            command = state['command'] or {}
            track = state['track']
            title = ' - '.join(value for value in (track.get('title'), track.get('artist')) if value)
            phase = command.get('status')
            action = command.get('action')
            processing = phase in ('pending', 'claimed', 'running')
            active = processing and command.get('remainingMs', 0) > 0
            for current, controls in (('generate_review', self.review_command_controls),
                                      ('translate_lyric', self.ai_lyrics_tab.command_controls)):
                button, track_label, status_label = controls
                button.setEnabled(not active)
                track_label.setText('正在播放：' + title if title else '暂无正在播放的歌曲')
                message = '' if state['online'] else '等待 SPlayer-Next AI 插件连接'
                if action == current:
                    if active:
                        subject = command.get('trackTitle') or track.get('title')
                        target = '《%s》' % subject if subject else '当前歌曲'
                        message = ('正在生成%s的 AI 乐评…' if current == 'generate_review' else
                                   '正在翻译%s的歌词…') % target
                    elif phase == 'done':
                        message = ('已生成最新乐评' if current == 'generate_review' else '双语歌词已回传')
                        if command.get('message'):
                            message += ' · ' + command['message']
                    elif phase == 'error':
                        message = command.get('message') or 'AI 请求失败，请重试。'
                    elif processing:
                        message = '等待超时，请重试。'
                elif active:
                    message = '另一项 AI 请求正在处理…'
                if not active and self._command_error and self._command_error[0] == current:
                    message = self._command_error[1]
                status_label.setText(message)
            if phase == 'done' and command.get('recordId') and command.get('id') != self._command_shown:
                self._command_shown = command['id']
                if action == 'generate_review':
                    self.tabs.setCurrentIndex(0)
                    self.refresh(command['recordId'], ensure_visible=True)
                else:
                    self.tabs.setCurrentIndex(1)
                    self.ai_lyrics_tab.refresh(force=True, record_id=command['recordId'])

        def _set_on_top(self, checked):
            visible = self.isVisible()
            self.controller.save(always_on_top=checked)
            self.setWindowFlag(Qt.WindowStaysOnTopHint, checked)
            if visible:
                self.setAttribute(Qt.WA_ShowWithoutActivating, True)
                self.show()
            if checked:
                self.controller.schedule_topmost()

        def _change_font(self, delta):
            size = max(12, min(22, self.controller.cfg['font_size'] + delta))
            self.controller.save(font_size=size)
            self._apply_font()

        def _apply_font(self):
            font = self.body.document().defaultFont()
            font.setPointSize(self.controller.cfg['font_size'])
            self.body.document().setDefaultFont(font)

        def _select(self, item, _previous):
            self._display(self.rows.get(item.data(Qt.UserRole)) if item is not None else None)

        def _display(self, row):
            if row is not None and row == self.selected:
                return
            self.selected = row
            self.title.setText(row['title'] if row else '暂无乐评')
            self.meta.setText(' · '.join(value for value in (
                row['artist'], row['album'], row['model'], _splayer_ai_review_time_label(row)
            ) if value) if row else '')
            self.copy_button.setEnabled(row is not None)
            self.delete_button.setEnabled(row is not None)
            self._apply_font()
            if row is None:
                self.body.setPlainText('从 SPlayer-Next 推送乐评后，可在这里阅读和回看。')
                return
            paragraphs = re.split(r'\r?\n[ \t]*\r?\n+', row['review'])
            self.body.setHtml(''.join('<p style="line-height:1.78; margin-bottom:12px;">' +
                                      html.escape(paragraph).replace('\n', '<br>') + '</p>'
                                      for paragraph in paragraphs))
            cursor = Gui.QTextCursor(self.body.document())
            cursor.select(Gui.QTextCursor.Document)
            spacing = Gui.QTextBlockFormat()
            spacing.setLineHeight(178, Gui.QTextBlockFormat.ProportionalHeight)
            cursor.mergeBlockFormat(spacing)

        def refresh(self, review_id=None, ensure_visible=False):
            query = self.search.text()
            rows = splayer_ai_reviews_list(query)
            if ensure_visible and query and not any(row['id'] == review_id for row in rows):
                blocked = self.search.blockSignals(True)
                self.search.clear()
                self.search.blockSignals(blocked)
                rows = splayer_ai_reviews_list()
            preferred = review_id or (self.selected['id'] if self.selected else None)
            self.rows = {row['id']: row for row in rows}
            total = self.controller.count
            self.count_label.setText(('显示 %d / %d 条' % (len(rows), total)) if self.search.text()
                                     else ('%d 条乐评' % len(rows)))
            self.clear_button.setEnabled(bool(total) or self.controller.store_unreadable)
            selected = -1
            blocked = self.history.blockSignals(True)
            try:
                self.history.clear()
                for index, row in enumerate(rows):
                    detail = ' · '.join(value for value in (row['artist'], _splayer_ai_review_time_label(row)) if value)
                    item = Widgets.QListWidgetItem(row['title'] + ('\n' + detail if detail else ''))
                    item.setData(Qt.UserRole, row['id'])
                    self.history.addItem(item)
                    if preferred == row['id']:
                        selected = index
                self.history.setCurrentRow(selected if selected >= 0 else (0 if rows else -1))
            finally:
                self.history.blockSignals(blocked)
            self._select(self.history.currentItem(), None)

        def present_review(self, review_id=None, activate=True):
            self.tabs.setCurrentIndex(0)
            rows = splayer_ai_reviews_list() if review_id is None else []
            self.refresh(review_id or (rows[0]['id'] if rows else None), ensure_visible=True)
            self.setAttribute(Qt.WA_ShowWithoutActivating, not activate)
            if activate and self.isMinimized():
                self.showNormal()
            else:
                self.show()
            if activate:
                self.raise_()
                self.activateWindow()

        def _copy(self):
            if self.selected:
                Widgets.QApplication.clipboard().setText(self.selected['review'])

        def _delete(self):
            if self.selected:
                result = splayer_ai_review_delete(self.selected['id'])
                self._after_edit(result)

        def _clear(self):
            answer = Widgets.QMessageBox.question(
                self, '清空 AI 乐评历史', '确定删除全部 AI 乐评？',
                Widgets.QMessageBox.Yes | Widgets.QMessageBox.No, Widgets.QMessageBox.No,
            )
            if answer == Widgets.QMessageBox.Yes:
                self._after_edit(splayer_ai_reviews_clear())

        def _after_edit(self, result):
            if result['ok']:
                self.controller.refresh()
            else:
                Widgets.QMessageBox.warning(self, 'AI 乐评', '无法保存历史修改。')

        def save_geometry(self):
            self.geometry_timer.stop()
            if self.isMaximized() or self.isMinimized():
                return
            self.controller.save(geometry=[self.x(), self.y(), self.width(), self.height()])

        def moveEvent(self, event):
            super().moveEvent(event)
            if self.isVisible():
                self.geometry_timer.start()

        def resizeEvent(self, event):
            super().resizeEvent(event)
            if self.isVisible():
                self.geometry_timer.start()

        def closeEvent(self, event):
            self._save_background_levels()
            self.save_geometry()
            event.accept()

    class _SPlayerAiReviewBadge(Widgets.QWidget):
        def __init__(self, controller):
            super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
            self.controller = controller
            self.drag_start = None
            self.drag_origin = None
            self.dragging = False
            self.setWindowTitle('AI 乐评桌面入口')
            self.setAttribute(Qt.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)
            self.setCursor(Qt.PointingHandCursor)
            layout = Widgets.QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
            self.label = Widgets.QLabel()
            self.label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self.label.setStyleSheet('QLabel { color: #eef1f6; background: rgba(28,34,43,230); '
                                     'border: 1px solid #54677e; border-radius: 17px; padding: 7px 13px; }')
            layout.addWidget(self.label)
            self.set_count(controller.count)
            saved = controller.cfg['badge_pos']
            area = screen_area(Core.QPoint(*saved) if saved else None)
            x, y = saved or (area.right() - self.width() - 23, area.bottom() - self.height() - 89)
            self.move(fit_point(x, y, self.width(), self.height(), area))

        def showEvent(self, event):
            super().showEvent(event)
            self.controller.schedule_topmost()

        def set_count(self, count):
            self.label.setText('AI 乐评' + (' · %d' % count if count else ''))
            self.adjustSize()
            if self.isVisible() and not self.dragging:
                self.move(fit_point(self.x(), self.y(), self.width(), self.height(), screen_area(self.pos())))

        def mousePressEvent(self, event):
            if event.button() == Qt.LeftButton:
                self.drag_start, self.drag_origin = event.globalPos(), self.pos()
                self.dragging = False
                event.accept()
            else:
                super().mousePressEvent(event)

        def _drag_to(self, point):
            offset = point - self.drag_start
            self.dragging = self.dragging or offset.x() ** 2 + offset.y() ** 2 > 25
            if self.dragging:
                self.move(self.drag_origin + offset)

        def mouseMoveEvent(self, event):
            if self.drag_start is not None and event.buttons() & Qt.LeftButton:
                self._drag_to(event.globalPos())
                event.accept()
            else:
                super().mouseMoveEvent(event)

        def mouseReleaseEvent(self, event):
            if event.button() != Qt.LeftButton or self.drag_start is None:
                super().mouseReleaseEvent(event)
                return
            self._drag_to(event.globalPos())
            self.drag_start = self.drag_origin = None
            if self.dragging:
                self.move(fit_point(self.x(), self.y(), self.width(), self.height(), screen_area(event.globalPos())))
                self.controller.save(badge_pos=[self.x(), self.y()])
            else:
                self.controller.toggle_window()
            self.dragging = False
            event.accept()

        def contextMenuEvent(self, event):
            menu = Widgets.QMenu(self)
            open_action = menu.addAction('打开 AI 乐评窗口')
            hide_action = menu.addAction('隐藏桌面悬浮入口')
            selected = menu.exec_(event.globalPos())
            if selected is open_action:
                self.controller.present()
            elif selected is hide_action:
                self.controller.set_badge_visible(False)

    return _SPlayerAiReviewWindow, _SPlayerAiReviewBadge


class _SPlayerAiReviewUi:
    def __init__(self, panel, button, q):
        self.window_type, self.badge_type = _splayer_ai_review_widget_types(q)
        self.q = q
        self.button = button
        self.window = self.badge = None
        self.cfg = splayer_ai_review_cfg()
        self.revision = None
        self.count = 0
        self.store_unreadable = False
        self._connect_topmost(panel)
        panel.destroyed.connect(self.dispose)

    def _connect_topmost(self, panel):
        self._topmost_panel = panel
        self._topmost_app = _splayer_ai_windows_app(self.q)
        self._topmost_pending = set()

    def schedule_topmost(self, delay=0):
        if self._topmost_app is None or delay in self._topmost_pending:
            return
        self._topmost_pending.add(delay)

        def refresh():
            self._topmost_pending.discard(delay)
            self._refresh_topmost()

        try:
            self.q['QtCore'].QTimer.singleShot(delay, _safe_slot(refresh))
        except Exception:
            self._topmost_pending.discard(delay)

    def _refresh_topmost(self):
        app = self._topmost_app
        if app is None:
            return
        review = self.window if self.cfg['always_on_top'] else None
        badge = self.badge if not getattr(self.badge, 'dragging', False) else None
        lyric = getattr(self._topmost_panel, 'lyric_window', None)
        _splayer_ai_reassert_topmost(app, (review, badge, lyric))

    def _disconnect_topmost(self):
        self._topmost_app = self._topmost_panel = None
        self._topmost_pending.clear()


    def save(self, **changes):
        changes = {key: value for key, value in changes.items() if self.cfg.get(key) != value}
        if changes:
            self.cfg.update(changes)
            try:
                save_ext_settings({'splayer_ai_review': changes})
            except Exception as exc:
                log('保存AI乐评窗口设置失败', exc=exc)
                try:
                    self._topmost_panel.status.setText('状态：乐评窗口设置未保存，请检查 ext_settings.json。')
                except Exception:
                    pass

    def set_badge_visible(self, checked):
        self.save(desktop_badge=bool(checked))
        self.sync_badge()
        if self.window is not None and self.window.desktop_badge.isChecked() != bool(checked):
            blocked = self.window.desktop_badge.blockSignals(True)
            self.window.desktop_badge.setChecked(bool(checked))
            self.window.desktop_badge.blockSignals(blocked)

    def sync_badge(self):
        if self.cfg['desktop_badge']:
            if self.badge is None:
                self.badge = self.badge_type(self)
            else:
                self.badge.set_count(self.count)
            if not self.badge.isVisible():
                self.badge.show()
        elif self.badge is not None:
            self.badge.hide()

    def refresh(self):
        self._refresh_topmost()
        page = getattr(self.window, 'ai_lyrics_tab', None)
        if page is not None:
            page.refresh()
            self.window.refresh_command()
        state = _SPLAYER_AI_REVIEWS
        with state['lock']:
            rows = _splayer_ai_review_rows()
            unreadable = rows is None
            self.count = len(rows or ())
            revision = state['revision']
            if revision == self.revision and unreadable == self.store_unreadable:
                return
            self.store_unreadable = unreadable
            popup = None if unreadable else state['pending_popup_id']
            if not unreadable:
                state['pending_popup_id'] = None
            self.revision = revision
        self.button.setToolTip('阅读 AI 乐评历史（%d 条），右键可重新显示桌面悬浮入口。' % self.count)
        self.sync_badge()
        if popup and splayer_ai_review_cfg()['auto_popup']:
            self.present(popup, activate=False)
        elif self.window is not None:
            self.window.refresh()

    def present(self, review_id=None, activate=True):
        if self.window is None:
            self.window = self.window_type(self)
        self.window.present_review(review_id, activate=activate)
        if hasattr(self.window, 'ai_lyrics_tab'):
            self.window.refresh_command()

    def toggle_window(self):
        if self.window is not None and self.window.isVisible() and not self.window.isMinimized():
            self.window.close()
        else:
            self.present()

    def context_menu(self, point):
        menu = self.q['QtWidgets'].QMenu(self.button)
        open_action = menu.addAction('打开 AI 乐评窗口')
        show_badge = menu.addAction('显示桌面悬浮入口')
        selected = menu.exec_(self.button.mapToGlobal(point))
        if selected is open_action:
            self.present()
        elif selected is show_badge:
            self.set_badge_visible(True)

    def dispose(self, *_args):
        self._disconnect_topmost()
        window, badge = self.window, self.badge
        self.window = self.badge = None
        for widget in (window, badge):
            if widget is None:
                continue
            try:
                if widget is window and widget.isVisible():
                    widget.save_geometry()
                widget.hide()
                widget.deleteLater()
            except RuntimeError as exc:
                # Qt can destroy a top-level badge before panel.destroyed runs.
                if 'has been deleted' not in str(exc):
                    raise


def _splayer_ai_review_ui_for(panel):
    q = _splayer_ai_review_qt()
    button = getattr(panel, '_ext_splayer_ai_review_btn', None)
    if q is None or button is None:
        return None
    ui = getattr(panel, '_ext_splayer_ai_review_ui', None)
    if ui is None:
        ui = _SPlayerAiReviewUi(panel, button, q)
        panel._ext_splayer_ai_review_ui = ui
        button.setContextMenuPolicy(q['Qt'].CustomContextMenu)
        button.customContextMenuRequested.connect(_safe_slot(ui.context_menu))
    return ui


def _splayer_ai_review_refresh(panel):
    try:
        ui = _splayer_ai_review_ui_for(panel)
        if ui is not None:
            ui.refresh()
    except Exception as exc:
        log('刷新AI乐评桌面窗口失败', exc=exc)


def _splayer_ai_review_open(panel):
    try:
        ui = _splayer_ai_review_ui_for(panel)
        if ui is not None:
            ui.refresh()
            ui.present()
    except Exception as exc:
        log('打开AI乐评桌面窗口失败', exc=exc)


_SPLAYER_AI_LYRICS = {
    'io_lock': threading.Lock(), 'snapshot_lock': threading.Lock(),
    'path': None, 'rows': None, 'revision': 0,
    'status': None, 'loading': False, 'checked_at': None,
}
_SPLAYER_TTML_XML_BAD = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')


def _splayer_ttml_text(value):
    return _SPLAYER_TTML_XML_BAD.sub('', value) if isinstance(value, str) else ''


def _splayer_ttml_time(value, default=None):
    if type(value) in (int, float) and 0 <= value <= 2**53 - 1:
        return int(round(value))
    return default


def _splayer_ttml_stamp(value):
    minutes, remainder = divmod(value, 60000)
    seconds, millis = divmod(remainder, 1000)
    return '%02d:%02d.%03d' % (minutes, seconds, millis)


def _splayer_ttml_platform_id(track):
    source = str(track.get('source') or '').strip().lower()
    platform = {'netease': 'ncmMusicId', 'ncm': 'ncmMusicId', 'qqmusic': 'qqMusicId', 'qq': 'qqMusicId'}
    name = platform.get(source, '')
    for value in (track.get('extId'), track.get('id')):
        if type(value) not in (str, int):
            continue
        value = str(value).strip()
        prefixed = re.fullmatch(r'(netease|ncm|qqmusic|qq)[:_.-]([A-Za-z0-9_-]{1,64})', value, re.I)
        if prefixed:
            detected = platform[prefixed[1].lower()]
            if name and name != detected:
                continue
            name = detected
            value = prefixed[2]
        if name == 'ncmMusicId' and re.fullmatch(r'[0-9]{1,40}', value):
            return name, value
        if name == 'qqMusicId' and re.fullmatch(r'[A-Za-z0-9_-]{1,64}', value):
            return name, value
    value = str(track.get('id') or '').strip()
    return '', value if re.fullmatch(r'[0-9]{1,40}', value) else ''


def _splayer_ttml_track_info(track):
    title = _splayer_ttml_text(track.get('title')).strip() or _splayer_ttml_text(track.get('name')).strip()
    artists = track.get('artists')
    names = []
    if isinstance(artists, list):
        for row in artists:
            name = _splayer_ttml_text(row.get('name') if isinstance(row, dict) else row).strip()
            if name:
                names.append(name)
    artist = ' / '.join(names) or _splayer_ttml_text(track.get('artist')).strip()
    album = track.get('album')
    album = _splayer_ttml_text(album.get('name') if isinstance(album, dict) else album).strip()
    return title, artist, album


def _splayer_ttml_language(value):
    candidate = str(value or '').strip()
    aliases = {'简体中文': 'zh-CN', '简中': 'zh-CN', '中文': 'zh-CN', '中文简体': 'zh-CN',
               '简体': 'zh-CN', '繁體中文': 'zh-TW', '繁体中文': 'zh-TW', '英语': 'en',
               '日语': 'ja', '韩语': 'ko'}
    return aliases.get(candidate, candidate if re.fullmatch(r'[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*', candidate)
                       else 'zh-CN')


def _splayer_ttml_rows(lines):
    rows = []
    for line in lines:
        if not isinstance(line, dict):
            continue
        words = []
        for word in line.get('words') if isinstance(line.get('words'), list) else ():
            if not isinstance(word, dict):
                continue
            label = _splayer_ttml_text(word.get('word') if isinstance(word.get('word'), str) else word.get('text'))
            if label:
                words.append((label, _splayer_ttml_time(word.get('startTime')), _splayer_ttml_time(word.get('endTime'))))
        word_text = ''.join(label for label, _, _ in words)
        text = _splayer_ttml_text(line.get('text'))
        timed = bool(word_text.strip() and any(
            start is not None and end is not None and end >= start for _, start, end in words))
        if not text.strip() and not word_text.strip():
            continue
        start = _splayer_ttml_time(line.get('startTime'))
        if start is None:
            start = min((begin for _, begin, _ in words if begin is not None), default=0)
        rows.append({
            'start': start, 'end': _splayer_ttml_time(line.get('endTime')),
            'text': word_text if timed else (text if text.strip() else word_text),
            'words': words if timed else [], 'duet': line.get('isDuet') is True,
            'bg': line.get('isBG') is True,
            'translation': _splayer_ttml_text(line.get('translatedLyric')).strip(),
            'roman': _splayer_ttml_text(line.get('romanLyric')).strip(),
        })
    rows.sort(key=lambda row: (row['start'], row['bg']))
    next_start = following = None
    for row in reversed(rows):
        start = row['start']
        if following != start:
            next_start = following
        if not row['bg']:
            following = start
        if row['end'] is None:
            row['end'] = next_start if next_start is not None else start + 3000
        word_end = max((end for _, begin, end in row['words']
                        if begin is not None and end is not None and end >= begin), default=start)
        row['end'] = max(start, row['end'], word_end)
    return rows


def _splayer_ttml_write_row(element, row, lang):
    import xml.etree.ElementTree as ET

    if row['words']:
        cursor, end = row['start'], row['end']
        for label, start, finish in row['words']:
            start = min(end, max(cursor, start if start is not None else cursor))
            finish = min(end, max(start, finish if finish is not None else start))
            ET.SubElement(element, 'span', {'begin': _splayer_ttml_stamp(start),
                                            'end': _splayer_ttml_stamp(finish)}).text = label
            cursor = start
    else:
        element.text = row['text']
    if row['translation']:
        ET.SubElement(element, 'span', {'ttm:role': 'x-translation', 'xml:lang': lang}).text = row['translation']
    if row['roman']:
        ET.SubElement(element, 'span', {'ttm:role': 'x-roman'}).text = row['roman']


def _splayer_render_export_ttml(track, lines, target_lang):
    import xml.etree.ElementTree as ET

    rows = _splayer_ttml_rows(lines)
    if not rows:
        raise ValueError('empty original lyrics')
    word_timed = any(row['words'] for row in rows)
    root = ET.Element('tt', {
        'xmlns': 'http://www.w3.org/ns/ttml',
        'xmlns:ttm': 'http://www.w3.org/ns/ttml#metadata',
        'xmlns:amll': 'http://www.example.com/ns/amll',
        'xmlns:itunes': 'http://music.apple.com/lyric-ttml-internal',
        'itunes:timing': 'Word' if word_timed else 'Line',
    })
    head = ET.SubElement(ET.SubElement(root, 'head'), 'metadata')
    for ident, type_ in (('v1', 'person'), ('v2', 'other')):
        ET.SubElement(head, 'ttm:agent', {'type': type_, 'xml:id': ident})
    title, artist, album = _splayer_ttml_track_info(track)
    platform, ident = _splayer_ttml_platform_id(track)
    for key, value in (('musicName', title), ('artists', artist), ('album', album), (platform, ident),
                       ('limbusAiLyric', '1')):
        if key and value:
            ET.SubElement(head, 'amll:meta', {'key': key, 'value': value})
    duration = _splayer_ttml_stamp(max(_splayer_ttml_time(track.get('duration'), 0), max(row['end'] for row in rows)))
    body = ET.SubElement(root, 'body', {'dur': duration})
    group = ET.SubElement(body, 'div', {'begin': '00:00.000', 'end': duration})
    lang = _splayer_ttml_language(target_lang)
    main_line, main_end, group_end = None, None, None
    for row in rows:
        bounds = {'begin': _splayer_ttml_stamp(row['start']), 'end': _splayer_ttml_stamp(row['end'])}
        if row['bg'] and main_line is not None and row['start'] <= main_end:
            bounds['ttm:role'] = 'x-bg'
            line = ET.SubElement(main_line, 'span', bounds)
            group_end = max(group_end, row['end'])
            main_line.set('end', _splayer_ttml_stamp(group_end))
        else:
            bounds.update({'ttm:agent': 'v2' if row['duet'] else 'v1', 'itunes:key': 'L%d' % (len(group) + 1)})
            line = ET.SubElement(group, 'p', bounds)
            if not row['bg']:
                main_line, main_end, group_end = line, row['end'], row['end']
        _splayer_ttml_write_row(line, row, lang)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding='unicode'), rows, word_timed


def splayer_build_export_ttml(track, lines, target_lang='zh-CN'):
    """Build AMLL TTML with original text, word timing and translations."""
    return _splayer_render_export_ttml(track, lines, target_lang)[0]


def splayer_local_lyric_status():
    enabled, directories = False, []
    for settings_path in _splayer_local_lyric_settings_candidates():
        data = _read_json(settings_path, None)
        if not isinstance(data, dict):
            continue
        nested = data.get('settings')
        section = data.get('localLyric', data.get('local_lyric'))
        if not isinstance(section, dict) and isinstance(nested, dict):
            section = nested.get('localLyric', nested.get('local_lyric'))
        if not isinstance(section, dict):
            continue
        enabled = section.get('enableLocalLyricOverride') is True
        values = section.get('repoDirs', section.get('repo_dirs'))
        if isinstance(values, str):
            values = [values]
        for value in values if isinstance(values, list) else ():
            if isinstance(value, dict):
                value = value.get('path') or value.get('dir') or value.get('root') or value.get('value')
            if not isinstance(value, str) or not value.strip():
                continue
            directory = os.path.normpath(os.path.expanduser(os.path.expandvars(value.strip())))
            if os.path.isabs(directory) and directory not in directories:
                directories.append(directory)
        break
    writable = next((path for path in directories if os.path.isdir(path) and os.access(path, os.W_OK)), '')
    return {'enabled': enabled, 'repo_dirs': directories, 'writable_dir': writable,
            'staging_dir': splayer_lyric_staging_dir(), 'ready': bool(enabled and writable)}


def _splayer_ai_lyric_auto_save_enabled():
    data = _load_raw_settings(peek=True).get('splayer_ai_review')
    return not isinstance(data, dict) or data.get('auto_save_lyric', True) is not False


def splayer_ai_lyrics_path():
    return os.path.join(_config_root(), 'ai_lyrics_index.json')


def _splayer_ai_lyric_index(*, reread=False):
    """Read the AI TTML index while holding the I/O lock."""
    state = _SPLAYER_AI_LYRICS
    path = splayer_ai_lyrics_path()
    with state['snapshot_lock']:
        old_path, old_rows = state['path'], state['rows']
    if not reread and old_path == path and old_rows is not None:
        return old_rows
    try:
        with open(path, encoding='utf-8') as source:
            rows = json.load(source)
        if not isinstance(rows, list) or any(
                not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id']
                or not isinstance(row.get('path'), str) or not os.path.isabs(row['path'])
                or os.path.splitext(row['path'])[1].lower() != '.ttml'
                or not isinstance(row.get('track'), dict)
                or not isinstance(row.get('preview'), list) or not isinstance(row.get('ttml_z'), str)
                or not isinstance(row.get('hash'), str) or not re.fullmatch(r'[0-9a-f]{64}', row['hash'])
                for row in rows) or len({row['id'] for row in rows}) != len(rows):
            raise ValueError('invalid AI lyric index')
    except FileNotFoundError:
        rows = []
    except (OSError, ValueError, RecursionError) as exc:
        if old_rows is not None or old_path != path:
            log('读取AI双语歌词索引失败', exc=exc)
        with state['snapshot_lock']:
            if old_rows is not None:
                state['revision'] += 1
            state.update(path=path, rows=None)
        return None
    rows = tuple(rows[:300])
    changed = old_rows != rows or old_path != path
    with state['snapshot_lock']:
        if changed:
            state['revision'] += 1
        state.update(path=path, rows=rows)
    return rows


def _splayer_ai_lyric_snapshot(*, refresh_status=False):
    """Return published data immediately, scheduling disk reads if needed."""
    state = _SPLAYER_AI_LYRICS
    now = time.monotonic()
    with state['snapshot_lock']:
        snapshot = (state['revision'], state['rows'] or (), state['status'])
        due = state['checked_at'] is None or now - state['checked_at'] >= 2
        if state['loading'] or not due or (state['rows'] is not None and not refresh_status):
            return snapshot
        state['loading'] = True

    def load():
        try:
            with state['io_lock']:
                _splayer_ai_lyric_index()
                status = splayer_local_lyric_status() if refresh_status else None
                if status is not None:
                    with state['snapshot_lock']:
                        state['status'] = status
        except Exception as exc:
            log('刷新AI双语歌词状态失败', exc=exc)
        finally:
            with state['snapshot_lock']:
                state.update(loading=False, checked_at=time.monotonic())

    try:
        threading.Thread(target=load, name='splayer-ai-lyric-index', daemon=True).start()
    except RuntimeError:
        with state['snapshot_lock']:
            state['loading'] = False
    return snapshot


def _splayer_ai_lyric_public_record(row):
    return {key: copy.deepcopy(value) for key, value in row.items() if key not in ('ttml_z', 'track', 'hash')}


def _splayer_ai_lyric_filter(rows, query):
    query = str(query or '').strip().casefold()
    return [_splayer_ai_lyric_public_record(row) for row in rows
            if not query or query in str(row.get('title') or '').casefold()
            or query in str(row.get('artist') or '').casefold()]


def splayer_ai_lyrics_list(query=''):
    _, rows, _ = _splayer_ai_lyric_snapshot()
    return _splayer_ai_lyric_filter(rows, query)


def _splayer_ai_lyric_track(payload):
    track = payload.get('track')
    if not isinstance(track, dict):
        raise ValueError('invalid track')
    title, artist, album = _splayer_ttml_track_info(track)
    if not title:
        raise ValueError('missing track title')
    result = {name: track[name] for name in ('id', 'extId', 'source', 'duration',
              'path', 'filePath', 'file_path', 'localPath') if type(track.get(name)) in (str, int, float)}
    result.update(title=title, artist=artist, album=album)
    return result


def _splayer_ai_lyric_target(track, status):
    repo = next((path for path in status['repo_dirs'] if _splayer_dir_writable(path)), '') if status['enabled'] else ''
    directory, mode = (repo, 'repo') if repo else (status['staging_dir'], 'staging')
    _, ident = _splayer_ttml_platform_id(track)
    stem = _splayer_safe_stem({'title': track['title'], 'track_id': ident})
    return os.path.join(os.path.realpath(directory), stem + '.ttml'), mode


def _splayer_managed_ai_lyric_path(path, status):
    if not os.path.isabs(path) or os.path.splitext(path)[1].lower() != '.ttml' or os.path.islink(path):
        raise ValueError('unsafe lyric file')
    resolved = os.path.realpath(path)
    candidate = os.path.normcase(resolved)
    if os.path.splitext(candidate)[1].lower() == '.ttml':
        for directory in (*status['repo_dirs'], status['staging_dir']):
            root = os.path.normcase(os.path.realpath(directory))
            try:
                if candidate != root and os.path.commonpath((candidate, root)) == root:
                    return resolved
            except ValueError:
                continue
    raise ValueError('lyric file is outside managed directories')


def _splayer_ai_lyric_file_hash(path):
    import hashlib
    import stat

    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise ValueError('unsafe lyric file')
    with open(path, 'rb') as source:
        digest = hashlib.sha256()
        for block in iter(lambda: source.read(65536), b''):
            digest.update(block)
        return digest.hexdigest()


def _splayer_ai_lyric_has_marker(xml):
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError('invalid lyric file') from exc
    return root.tag == '{http://www.w3.org/ns/ttml}tt' and root.find(
        "./tt:head/tt:metadata/amll:meta[@key='limbusAiLyric'][@value='1']",
        {'tt': 'http://www.w3.org/ns/ttml', 'amll': 'http://www.example.com/ns/amll'},
    ) is not None


def _splayer_ai_lyric_remove_file(row, status):
    import hashlib
    import stat

    path = _splayer_managed_ai_lyric_path(row['path'], status)
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise ValueError('unsafe lyric file')
        with open(path, 'rb') as source:
            xml = source.read(8 * 1024 * 1024 + 1)
        if len(xml) > 8 * 1024 * 1024 or hashlib.sha256(xml).hexdigest() != row['hash']:
            raise ValueError('lyric file has changed')
        if not _splayer_ai_lyric_has_marker(xml):
            raise ValueError('lyric file has no ownership marker')
    except FileNotFoundError:
        return None
    moved = path + '.' + uuid.uuid4().hex + '.tmp'
    os.replace(path, moved)
    return path, moved


def _splayer_commit_ai_lyric(rows):
    state = _SPLAYER_AI_LYRICS
    with state['snapshot_lock']:
        path = state['path']
    _write_json_atomic(path, rows)
    snapshot = tuple(rows)
    with state['snapshot_lock']:
        state.update(rows=snapshot, revision=state['revision'] + 1)
        return state['revision']


def _splayer_write_ai_lyric(rows, previous, record, ttml, overwrite, *, before_commit=None):
    """Commit the file and index under the I/O lock, rolling back on index failure."""
    import hashlib

    state = _SPLAYER_AI_LYRICS
    status = splayer_local_lyric_status()
    with state['snapshot_lock']:
        state['status'] = status
        state['checked_at'] = time.monotonic()
    path, mode = _splayer_ai_lyric_target(record['track'], status)
    digest = hashlib.sha256(ttml.encode('utf-8')).hexdigest()
    # Keep foreign or edited files intact, even if their content equals our export.
    canonical = os.path.normcase
    occupied = {canonical(row['path']) for row in rows if row is not previous}
    directory, name = os.path.split(path)
    identity = json.dumps([record['track'].get('source'), record['track_key']])
    marker = hashlib.sha256(identity.encode('utf-8')).hexdigest()[:12]
    candidates = [path, os.path.join(directory, marker + '.' + name)]
    if previous and canonical(os.path.dirname(previous['path'])) == canonical(directory):
        old_name = os.path.basename(previous['path'])
        if re.fullmatch(re.escape(marker) + r'\.[0-9a-f]{12}\.' + re.escape(name), old_name):
            candidates.insert(0, previous['path'])
    candidates.append(os.path.join(directory, marker + '.' + uuid.uuid4().hex[:12] + '.' + name))
    for candidate in candidates:
        if canonical(candidate) in occupied:
            continue
        try:
            path = _splayer_managed_ai_lyric_path(candidate, status)
            on_disk = _splayer_ai_lyric_file_hash(path)
        except FileNotFoundError:
            on_disk = None
            break
        except ValueError:
            continue
        if not overwrite and on_disk != digest:
            return {'ok': False, 'reason': 'exists', 'path': path}
        if not previous or canonical(previous['path']) != canonical(path) or previous['hash'] != on_disk:
            continue
        with open(path, 'rb') as stream:
            old_xml = stream.read(8 * 1024 * 1024 + 1)
        if len(old_xml) <= 8 * 1024 * 1024 and _splayer_ai_lyric_has_marker(old_xml):
            break
    else:
        return {'ok': False, 'reason': 'lyric-path-conflict'}
    if before_commit is not None:
        before_commit()
    result = {'ok': True, 'path': path, 'dir': os.path.dirname(path), 'mode': mode,
              'repo_enabled': status['enabled'], 'format': 'ttml', 'word_timed': record['word_timed'],
              'translated_lines': record['translated_lines'], 'ttml': ttml}
    if (previous and all(previous.get(k) == record.get(k) for k in ('track', 'target_lang'))
            and previous['path'] == path and previous.get('mode') == mode
            and previous['hash'] == on_disk == digest):
        with state['snapshot_lock']:
            revision = state['revision']
        return dict(result, record=_splayer_ai_lyric_public_record(previous), revision=revision)
    if on_disk is not None and on_disk != digest and not overwrite:
        return {'ok': False, 'reason': 'exists', 'path': path}

    backup = None
    written = False
    try:
        if on_disk != digest:
            if on_disk is not None:
                import shutil

                backup = path + '.' + uuid.uuid4().hex + '.tmp'
                shutil.copyfile(path, backup)
                if _splayer_ai_lyric_file_hash(backup) != on_disk or _splayer_ai_lyric_file_hash(path) != on_disk:
                    return {'ok': False, 'reason': 'lyric-path-conflict'}
            _write_text_atomic(path, ttml, create_only=on_disk is None)
            written = True
        record = dict(record, path=path, mode=mode, hash=digest, updated_at=int(time.time() * 1000))
        revision = _splayer_commit_ai_lyric(([record] + [row for row in rows if row is not previous])[:300])
    except Exception:
        if written and _splayer_ai_lyric_file_hash(path) == digest:
            if backup is not None:
                original, backup = backup, None
                os.replace(original, path)
            else:
                os.unlink(path)
        raise
    finally:
        if backup is not None:
            try:
                os.unlink(backup)
            except OSError:
                pass
    if previous and os.path.normcase(previous['path']) != os.path.normcase(path):
        try:
            old = _splayer_ai_lyric_remove_file(previous, status)
            if old:
                os.unlink(old[1])
        except (OSError, ValueError) as exc:
            log('清理旧AI双语歌词失败', exc=exc)
    return dict(result, record=_splayer_ai_lyric_public_record(record), revision=revision)


def splayer_save_ai_lyric_to_player(payload, overwrite=True, *, before_commit=None):
    import zlib

    if not isinstance(payload, dict) or not isinstance(payload.get('lines'), list) or not payload['lines']:
        return {'ok': False, 'reason': 'invalid-lyric-payload'}
    try:
        track = _splayer_ai_lyric_track(payload)
        lang = _splayer_ttml_language(payload.get('targetLang') or payload.get('target_lang'))
        ttml, rows, word_timed = _splayer_render_export_ttml(track, payload['lines'], lang)
    except ValueError:
        return {'ok': False, 'reason': 'invalid-lyric-payload'}
    key = _splayer_plugin_track_key(track) or 'title:' + track['title'].casefold() + '\n' + track['artist'].casefold()
    with _SPLAYER_AI_LYRICS['io_lock']:
        saved = _splayer_ai_lyric_index(reread=True)
        if saved is None:
            return {'ok': False, 'reason': 'lyric-index-corrupt'}
        previous = next((row for row in saved if row.get('track_key') == key and
                         row.get('track', {}).get('source') == track.get('source')), None)
        record = {
            'id': previous['id'] if previous else uuid.uuid4().hex,
            'track_key': key, 'track': track, 'target_lang': lang,
            'title': track['title'], 'artist': track['artist'], 'format': 'ttml', 'word_timed': word_timed,
            'translated_lines': sum(bool(row['translation']) for row in rows),
            'preview': [[row['start'], row['text'], row['translation']] for row in rows],
            'ttml_z': base64.b64encode(zlib.compress(ttml.encode('utf-8'))).decode('ascii'),
        }
        try:
            result = _splayer_write_ai_lyric(saved, previous, record, ttml, overwrite, before_commit=before_commit)
        except (OSError, ValueError) as exc:
            log('写入AI双语TTML失败', exc=exc)
            return {'ok': False, 'reason': 'lyric-write-failed'}
    if result.get('ok'):
        _evict_auto_lyric_cache_for_track(_get_ext_panel(), track['title'], track['artist'], track.get('id'))
    return result


def splayer_rewrite_ai_lyric(review_id):
    import hashlib
    import zlib

    with _SPLAYER_AI_LYRICS['io_lock']:
        rows = _splayer_ai_lyric_index(reread=True)
        if rows is None:
            return {'ok': False, 'reason': 'lyric-index-corrupt'}
        record = next((row for row in rows if row['id'] == review_id), None)
        if record is None:
            return {'ok': False, 'reason': 'lyric-not-found'}
        try:
            decoder = zlib.decompressobj()
            xml = decoder.decompress(base64.b64decode(record['ttml_z'], validate=True), 8 * 1024 * 1024)
            if not decoder.eof or decoder.unused_data or hashlib.sha256(xml).hexdigest() != record['hash']:
                raise ValueError('invalid stored TTML')
            updated = record
            if not _splayer_ai_lyric_has_marker(xml):
                xml = xml.replace(b'</metadata>', b'<amll:meta key="limbusAiLyric" value="1" /></metadata>', 1)
                if not _splayer_ai_lyric_has_marker(xml):
                    raise ValueError('invalid legacy TTML metadata')
                updated = dict(record, ttml_z=base64.b64encode(zlib.compress(xml)).decode('ascii'))
            return _splayer_write_ai_lyric(rows, record, updated, xml.decode('utf-8'), True)
        except (OSError, ValueError, zlib.error) as exc:
            log('重新写入AI双语TTML失败', exc=exc)
            return {'ok': False, 'reason': 'lyric-write-failed'}


def splayer_delete_ai_lyric(lyric_id):
    with _SPLAYER_AI_LYRICS['io_lock']:
        rows = _splayer_ai_lyric_index(reread=True)
        if rows is None:
            return {'ok': False, 'reason': 'lyric-index-corrupt'}
        record = next((row for row in rows if row['id'] == lyric_id), None)
        if record is None:
            return {'ok': False, 'reason': 'lyric-not-found'}
        try:
            moved = _splayer_ai_lyric_remove_file(record, splayer_local_lyric_status())
            try:
                revision = _splayer_commit_ai_lyric([row for row in rows if row is not record])
            except Exception:
                if moved:
                    os.replace(moved[1], moved[0])
                raise
        except (OSError, ValueError) as exc:
            log('删除AI双语歌词失败', exc=exc)
            return {'ok': False, 'reason': 'lyric-delete-failed'}
        if moved:
            try:
                os.unlink(moved[1])
            except OSError as exc:
                log('清理AI双语歌词临时文件失败', exc=exc)
        return {'ok': True, 'revision': revision}


def _splayer_ai_lyrics_tab(q):
    Qt, Core, Gui, Widgets = q['Qt'], q['QtCore'], q['QtGui'], q['QtWidgets']

    class SPlayerAiLyricsTab(Widgets.QWidget):
        def __init__(self):
            super().__init__()
            self.revision = None
            self.query = None
            self.status_dir = splayer_lyric_staging_dir()
            self.selected = None
            self.rows = {}
            self.operation = None
            layout = Widgets.QVBoxLayout(self)
            layout.setContentsMargins(5, 6, 5, 5)
            control_card = Widgets.QFrame()
            control_card.setObjectName('workbenchControls')
            controls = Widgets.QVBoxLayout(control_card)
            controls.setContentsMargins(10, 8, 10, 8)
            controls.setSpacing(5)
            bar, self.command_controls = _splayer_workbench_action_bar(q, '立即翻译当前歌曲并回传')
            controls.addLayout(bar)
            toolbar = Widgets.QHBoxLayout()
            self.status_label = Widgets.QLabel()
            self.status_label.setTextFormat(Qt.PlainText)
            self.status_label.setWordWrap(True)
            toolbar.addWidget(self.status_label, 1)
            copy_dir = Widgets.QPushButton('复制歌词库路径')
            open_dir = Widgets.QPushButton('打开歌词目录')
            auto = Widgets.QCheckBox('收到 AI 翻译自动回传写入')
            auto.setChecked(_splayer_ai_lyric_auto_save_enabled())
            copy_dir.clicked.connect(self.copy_directory)
            open_dir.clicked.connect(self.open_directory)
            auto.toggled.connect(_safe_slot(self.set_auto_save))
            for widget in (copy_dir, open_dir, auto):
                toolbar.addWidget(widget)
            controls.addLayout(toolbar)
            layout.addWidget(control_card)

            splitter = Widgets.QSplitter(Qt.Horizontal)
            left, right = Widgets.QFrame(), Widgets.QFrame()
            left.setObjectName('historyCard')
            right.setObjectName('readingCard')
            splitter.addWidget(left)
            splitter.addWidget(right)
            splitter.setChildrenCollapsible(False)
            splitter.setStretchFactor(1, 1)
            splitter.setSizes([310, 690])
            layout.addWidget(splitter, 1)

            history_layout = Widgets.QVBoxLayout(left)
            self.search = Widgets.QLineEdit()
            self.search.setPlaceholderText('搜索歌名 / 歌手...')
            self.search.textChanged.connect(lambda _query: self.refresh())
            self.history = Widgets.QListWidget()
            self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.history.setTextElideMode(Qt.ElideRight)
            self.history.currentItemChanged.connect(self.select_record)
            history_layout.addWidget(self.search)
            history_layout.addWidget(self.history, 1)
            reading_layout = Widgets.QVBoxLayout(right)
            self.heading = Widgets.QLabel('暂无双语歌词')
            self.heading.setObjectName('reviewTitle')
            self.heading.setTextFormat(Qt.PlainText)
            self.heading.setWordWrap(True)
            self.preview = Widgets.QTextBrowser()
            self.preview.setOpenLinks(False)
            self.preview.setOpenExternalLinks(False)
            self.preview.setReadOnly(True)
            self.preview.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            buttons = Widgets.QHBoxLayout()
            buttons.addStretch()
            self.actions = []
            for name, callback in (
                    ('复制全文', self.copy_preview), ('重新写入播放器', self.rewrite),
                    ('删除记录与文件', self.delete)):
                action = Widgets.QPushButton(name)
                action.clicked.connect(callback)
                action.setEnabled(False)
                buttons.addWidget(action)
                self.actions.append(action)
            reading_layout.addWidget(self.heading)
            reading_layout.addWidget(self.preview, 1)
            reading_layout.addLayout(buttons)
            self.refresh(force=True)

        def refresh_status(self, status):
            ready = status and status['ready']
            if status:
                self.status_dir = status['writable_dir'] if ready else status['staging_dir']
            if status is None:
                message = '正在检查 SPlayer-Next 本地歌词库…'
            elif ready:
                message = '歌词库已就绪 · 写入即生效'
            else:
                message = '歌词库待配置 · 请在播放器的「本地歌词」设置中添加目录'
            if self.status_label.text() != message:
                self.status_label.setText(message)
            self.status_label.setToolTip(self.status_dir)

        def refresh(self, force=False, record_id=None):
            if self.operation is not None:
                done, result, warning = self.operation
                if done.is_set():
                    self.operation = None
                    if not result[0]:
                        Widgets.QMessageBox.warning(self, 'AI 双语歌词', warning)
                    force = True
            revision, snapshot, status = _splayer_ai_lyric_snapshot(refresh_status=self.isVisible() or force)
            self.refresh_status(status)
            query = self.search.text()
            if record_id and query:
                blocked = self.search.blockSignals(True)
                self.search.clear()
                self.search.blockSignals(blocked)
                query = ''
            if not force and revision == self.revision and query == self.query:
                return
            self.revision, self.query = revision, query
            previous = record_id or (self.selected['id'] if self.selected else None)
            rows = _splayer_ai_lyric_filter(snapshot, query)
            self.rows = {row['id']: row for row in rows}
            blocked = self.history.blockSignals(True)
            try:
                self.history.clear()
                index = -1
                for offset, row in enumerate(rows):
                    timing = '[逐字 TTML]' if row.get('word_timed') else '[逐行 TTML]'
                    mode = '[已入库]' if row.get('mode') == 'repo' else '[待添目录]'
                    item = Widgets.QListWidgetItem('%s\n%s %s %s' %
                                                   (row.get('title', ''), row.get('artist', ''), timing, mode))
                    item.setData(Qt.UserRole, row['id'])
                    self.history.addItem(item)
                    if row['id'] == previous:
                        index = offset
                self.history.setCurrentRow(index if index >= 0 else (0 if rows else -1))
            finally:
                self.history.blockSignals(blocked)
            self.select_record(self.history.currentItem(), None)

        def select_record(self, item, _previous):
            self.selected = self.rows.get(item.data(Qt.UserRole)) if item else None
            row = self.selected
            self.heading.setText(row.get('title', '') if row else '暂无双语歌词')
            for index, action in enumerate(self.actions):
                action.setEnabled(row is not None and (index == 0 or self.operation is None))
            rendered = []
            for line in row.get('preview', []) if row else []:
                if isinstance(line, list) and len(line) == 3 and type(line[0]) is int:
                    rendered.append('[%s] %s' % (_splayer_ttml_stamp(line[0]), line[1]))
                    if line[2]:
                        rendered.append('              %s' % line[2])
            self.preview.setPlainText('\n'.join(rendered))

        def set_auto_save(self, checked):
            try:
                save_ext_settings({'splayer_ai_review': {'auto_save_lyric': bool(checked)}})
            except Exception as exc:
                _settings_save_failed(self, 'AI 歌词自动回传', exc, dialog=self)

        def copy_directory(self):
            if self.status_dir == splayer_lyric_staging_dir():
                _ensure_splayer_lyric_staging_dir()
            Widgets.QApplication.clipboard().setText(self.status_dir)

        def open_directory(self):
            try:
                os.makedirs(self.status_dir, exist_ok=True)
                if Gui.QDesktopServices.openUrl(Core.QUrl.fromLocalFile(self.status_dir)):
                    return
            except OSError:
                pass
            Widgets.QMessageBox.warning(self, 'AI 双语歌词', '无法打开歌词目录。')

        def copy_preview(self):
            Widgets.QApplication.clipboard().setText(self.preview.toPlainText())

        def run_file_action(self, action, lyric_id, warning):
            if self.operation is not None:
                return
            done, result = threading.Event(), []
            self.operation = done, result, warning
            for button in self.actions[1:]:
                button.setEnabled(False)

            def run():
                try:
                    result.append(action(lyric_id)['ok'])
                except Exception as exc:
                    log('处理AI双语歌词文件失败', exc=exc)
                    result.append(False)
                finally:
                    done.set()

            try:
                threading.Thread(target=run, name='splayer-ai-lyric-action', daemon=True).start()
            except RuntimeError:
                result.append(False)
                done.set()

        def rewrite(self):
            if self.selected:
                self.run_file_action(splayer_rewrite_ai_lyric, self.selected['id'],
                                     '无法重新写入，请检查歌词目录或历史索引。')

        def delete(self):
            if not self.selected or self.operation is not None:
                return
            lyric_id = self.selected['id']
            answer = Widgets.QMessageBox.question(
                self, '删除 AI 双语歌词', '确定删除此记录与对应的 TTML 文件？',
                Widgets.QMessageBox.Yes | Widgets.QMessageBox.No, Widgets.QMessageBox.No,
            )
            if answer != Widgets.QMessageBox.Yes:
                return
            self.run_file_action(splayer_delete_ai_lyric, lyric_id, '删除失败，请检查文件归属、是否被修改或占用。')

    return SPlayerAiLyricsTab()


def _install_splayer_direct_ui(panel):
    """Add the SPlayer-Next checkbox and live one-line status to the panel."""
    try:
        _EXT_PANEL['ref'] = _weak(panel)
        _install_splayer_player_option(panel)
    except Exception as exc:
        log('SPlayer-Next播放器选项安装失败', exc=exc)
    if getattr(panel, '_ext_splayer_check', None) is not None:
        return True
    anchor = (_MIXED.get('btn') or getattr(panel, 'player_combo', None)
              or getattr(panel, 'source_combo', None) or getattr(panel, '_ext_typography_card', None)
              or getattr(panel, 'h51_size_range_check', None))
    if anchor is None:
        return False
    q = _qt()
    Widgets = q['QtWidgets']
    try:
        if Widgets.QApplication.instance() is None:
            return False
    except Exception:
        return False
    check = Widgets.QCheckBox('SPlayer直连')
    check.setObjectName('extSplayerDirectCheck')
    check.setChecked(bool(splayer_direct_cfg().get('enabled')))
    check.setToolTip('SPlayer-Next 直连模式：开启后检测到 SPlayer-Next 播放时直接拉取毫秒时钟与逐字/双语歌词，'
                     '换用其他播放器自动回退。')
    label = Widgets.QLabel('')
    label.setObjectName('extSplayerDirectStatus')
    label.setToolTip('SPlayer-Next 本机 HTTP 直连状态；离线时每 2 秒轻量探活。')
    # 1.16.0: compact, opt-in writeback.  It only ever becomes clickable when the
    # bridge saw an empty lyric for the current track and the native chain found one.
    upload_btn = Widgets.QPushButton('回传歌词')
    upload_btn.setObjectName('extSplayerUploadBtn')
    upload_btn.setToolTip('仅在 SPlayer-Next 无歌词且提词器兜底扒到歌词时可用')
    upload_btn.setEnabled(False)
    plugin_btn = Widgets.QPushButton('导出插件')
    plugin_btn.setObjectName('extSplayerPluginBtn')
    plugin_btn.setToolTip(
        '导出提词器内置的 SPlayer-Next 联动插件（limbus-lyric-bridge.js），\n'
        '无需额外下载，在 SPlayer-Next「设置 → 插件管理 → 导入本地插件」中导入即可。')

    review_btn = Widgets.QPushButton('AI乐评')
    review_btn.setObjectName('extSplayerAiReviewBtn')
    review_btn.setToolTip('阅读 AI 乐评历史，右键可重新显示桌面悬浮入口。')

    refresh_mode = _splayer_build_mode_card(panel, anchor, check, label, review_btn, upload_btn, plugin_btn)
    if refresh_mode is None:
        return False

    def _refresh_status(*_args):
        _splayer_ai_review_refresh(panel)
        try:
            state = splayer_direct_status()
            if not state.get('enabled'):
                tip = 'SPlayer-Next 直连：已关闭'
            elif state.get('online'):
                mode = '播放中' if str(state.get('state')) == 'playing' else '已暂停'
                lyric = '逐字' if state.get('word_timed') else (
                    '歌词' if state.get('lyric_cached') else '无词')
                tip = 'SPlayer-Next 直连：%s · %s · %s' % (
                    mode, lyric, str(state.get('title') or '')[:32])
            else:
                tip = 'SPlayer-Next 直连：等待 SPlayer-Next（请确认已开启外部 API）'
            ai_message = _splayer_ai_install_message(_SPLAYER_AI_INSTALL['result'])
            if ai_message:
                tip += '\n' + ai_message
            refresh_mode(state)
            label.setToolTip(tip)
            check.setToolTip(tip + '\n换用网易云/QQ/酷狗等其他播放器时会自动回退原有链路。')
            _refresh_upload_button(state)
            # 1.18.0: a new SPlayer lyric (polled or pushed) must reach the
            # screen immediately, even for an imported track that started with
            # no lyric at all.
            if state.get('enabled') and state.get('lyric_cached'):
                cur_tid = str(state.get('track_id') or '')
                cur_rev = int(state.get('lyric_revision') or 0)
                prev_tid = str(getattr(panel, '_ext_splayer_seen_track', '') or '')
                prev_rev = int(getattr(panel, '_ext_splayer_seen_rev', 0) or 0)
                if cur_rev > 0 and (cur_rev != prev_rev or cur_tid != prev_tid):
                    if _sync_splayer_lyric_ready(panel, state, cur_tid, cur_rev):
                        panel._ext_splayer_seen_track = cur_tid
                        panel._ext_splayer_seen_rev = cur_rev
        except Exception:
            pass

    def _refresh_upload_button(state):
        try:
            state = state if isinstance(state, dict) else {}
            candidate = splayer_fallback_candidate()
            uploaded_path = ''
            if isinstance(candidate, dict):
                uploaded_path = str(candidate.get('uploaded_path') or '').strip()
            online = bool(state.get('online'))
            has_lyric = bool(
                int(state.get('lyric_line_count') or 0) > 0
                or state.get('lyric_cached'))
            unavailable_tip = '仅在 SPlayer-Next 无歌词且提词器兜底扒到歌词时可用'
            if not isinstance(candidate, dict):
                upload_btn.setEnabled(False)
                upload_btn.setText('回传歌词')
                upload_btn.setToolTip(unavailable_tip)
            elif uploaded_path:
                upload_btn.setEnabled(online)
                upload_btn.setText('已回传')
                upload_btn.setToolTip('已写入：%s' % uploaded_path)
            elif not online or has_lyric:
                upload_btn.setEnabled(False)
                upload_btn.setText('回传歌词')
                upload_btn.setToolTip(unavailable_tip)
            else:
                upload_btn.setEnabled(True)
                upload_btn.setText('回传歌词')
                upload_btn.setToolTip(
                    '提词器已为当前无词曲目扒取歌词，点击确认是否写入 SPlayer-Next')
        except Exception:
            pass

    def _toggled(state):
        enabled = bool(state)
        try:
            save_ext_settings({'splayer_direct': {'enabled': enabled}})
            note = ''
        except Exception as exc:
            note = '（仅本次生效，请检查 ext_settings.json）'
            log('SPlayer直连设置保存失败', exc=exc)
        try:
            with _SPLAYER['lock']:
                _SPLAYER['enabled'] = enabled
                _SPLAYER['cfg_at'] = time.monotonic()
        except Exception:
            pass
        if enabled:
            _splayer_trigger_ai_plugin_autoinstall(reason='direct-enabled')
            _splayer_bridge(auto_start=True)
            _splayer_select_mode_player(panel, True)
        else:
            _splayer_stop()
        _refresh_status()
        try:
            panel.status.setText('状态：SPlayer-Next 直连模式%s' % ('已开启' if enabled else '已关闭') + note)
        except Exception:
            pass
        log('SPlayer直连开关已切换', detail='enabled=%d' % (1 if enabled else 0))

    def _upload_clicked(*_args):
        """Confirm and write the fallback lyric back into SPlayer-Next."""
        candidate = splayer_fallback_candidate()
        if not isinstance(candidate, dict):
            _refresh_status()
            return
        try:
            target = splayer_resolve_upload_target(candidate)
        except Exception as exc:
            log('SPlayer回传歌词路径解析失败', exc=exc)
            target = {}
        path = str(target.get('path') or '')
        mode = str(target.get('mode') or 'staging')
        try:
            lrc_text = splayer_build_export_lrc(
                candidate.get('title'), candidate.get('artist'),
                candidate.get('main_lyric'), candidate.get('trans_lyric') or '')
        except Exception:
            lrc_text = ''
        preview = []
        for line in lrc_text.splitlines():
            text = line.strip()
            if not text or text.startswith('[ti:') or text.startswith('[ar:'):
                continue
            preview.append(text)
            if len(preview) >= 3:
                break
        message = '曲目：%s\n歌手：%s\n来源：%s\n\n预览：\n%s\n\n写入路径：\n%s' % (
            str(candidate.get('title') or '未知曲目'),
            str(candidate.get('artist') or '未知歌手'),
            str(candidate.get('provider') or '提词器多源'),
            '\n'.join(preview) if preview else '（暂无可用歌词行）',
            path or '（尚未解析出可写路径）')
        if mode == 'staging':
            message += ('\n\n该目录尚未被 SPlayer-Next 索引；写完可在'
                        '「设置 → 本地歌词」把它添加为歌词库目录。')
        answer = Widgets.QMessageBox.question(
            panel, '回传歌词到 SPlayer-Next', message,
            Widgets.QMessageBox.Yes | Widgets.QMessageBox.No,
            Widgets.QMessageBox.No)
        if answer != Widgets.QMessageBox.Yes:
            return
        result = splayer_upload_lyric_to_player(candidate, overwrite=True)
        if isinstance(result, dict) and result.get('ok'):
            written = str(result.get('path') or path)
            upload_btn.setText('已回传')
            upload_btn.setEnabled(True)
            upload_btn.setToolTip('已写入：%s' % written)
            status_text = '状态：歌词已回传 SPlayer-Next（%s）' % written
            if str(result.get('mode') or '') == 'staging':
                status_text += ('；可在 SPlayer-Next「设置 → 本地歌词」添加目录：%s'
                                % os.path.dirname(written))
        else:
            reason = str((result or {}).get('reason') or 'unknown')
            status_text = '状态：歌词回传失败（%s）' % reason
        try:
            panel.status.setText(status_text)
        except Exception:
            pass
        _refresh_status()

    def _export_plugin_clicked(*_args):
        result = splayer_export_builtin_plugin()
        ai_result = splayer_auto_install_ai_plugin()
        with _SPLAYER_AI_INSTALL['lock']:
            previous_ai = _SPLAYER_AI_INSTALL['result'] or {}
            if ai_result.get('action') == 'up_to_date' and previous_ai.get('needs_restart'):
                if ai_result.get('script_path') == previous_ai.get('script_path'):
                    ai_result = previous_ai
            if ai_result.get('ok') or not previous_ai.get('ok'):
                _SPLAYER_AI_INSTALL['result'] = ai_result
        ai_message = _splayer_ai_install_message(ai_result)
        if ai_result.get('ok'):
            ai_message += '\nAI 音乐助手插件路径：\n' + ai_result['script_path']
        if isinstance(result, dict) and result.get('ok'):
            written = str(result.get('path') or '')
            try:
                import subprocess
                subprocess.Popen(['explorer.exe', '/select,' + os.path.normpath(written)],
                                 close_fds=True, creationflags=_project_creation_flags())
            except Exception:
                pass
            try:
                Widgets.QMessageBox.information(
                    panel,
                    '已导出内置 SPlayer-Next 插件',
                    '已将内置联动插件导出至：\n%s\n\n'
                    '安装步骤：\n'
                    '1. 打开 SPlayer-Next → 设置 → 外部 API，开启「外部 API」\n'
                    '2. 打开 SPlayer-Next → 设置 → 插件管理 → 导入本地插件\n'
                    '3. 选择上述 limbus-lyric-bridge.js 并启用即可。\n\n%s'
                    % (written, ai_message))
            except Exception:
                pass
            try:
                panel.status.setText('状态：已导出内置 SPlayer 插件（%s）' % written)
            except Exception:
                pass
        else:
            reason = str((result or {}).get('reason') or 'unknown')
            try:
                panel.status.setText('状态：导出 SPlayer 插件失败（%s）' % reason)
            except Exception:
                pass

    check.toggled.connect(_safe_slot(_toggled))
    upload_btn.clicked.connect(_safe_slot(_upload_clicked))
    plugin_btn.clicked.connect(_safe_slot(_export_plugin_clicked))
    review_btn.clicked.connect(_safe_slot(lambda: _splayer_ai_review_open(panel)))
    panel._ext_splayer_check = check
    panel._ext_splayer_status = label
    panel._ext_splayer_upload_btn = upload_btn
    panel._ext_splayer_plugin_btn = plugin_btn
    panel._ext_splayer_ai_review_btn = review_btn
    panel._ext_sync_mode_refresh = _safe_slot(_refresh_status)
    combo = getattr(panel, 'player_combo', None)
    if combo is not None:
        combo.currentTextChanged.connect(panel._ext_sync_mode_refresh)
        # Only explicit user selections should turn off an existing direct configuration.
        def choose_player():
            name = combo.currentText()
            if name:
                check.setChecked(name == SPLAYER_PLAYER_NAME)

        if hasattr(combo, 'activated'):
            combo.activated.connect(_safe_slot(choose_player))
    _refresh_status()
    try:
        timer = q['QtCore'].QTimer(check)
        timer.setInterval(600)
        timer.timeout.connect(_safe_slot(_refresh_status))
        timer.start()
        panel._ext_splayer_timer = timer
    except Exception:
        pass
    _STATE['splayer_ui'] = True
    log('SPlayer直连开关已安装', detail='anchor=%s | %s' % (
        anchor.objectName() or type(anchor).__name__,
        '已开启' if splayer_direct_cfg().get('enabled') else '关闭'))
    return True


# --------------------------------------------------------------------------------------
# 显示语气词/和声 UI (1.15.2)
# --------------------------------------------------------------------------------------
_VOCALIZATIONS_TOOLTIP = (
    '开启后保留歌曲中的语气词、拟声词与背景和声'
    '（含 SPlayer-Next 背景伴唱及同时间戳/短间隔衬词），不再被自动合并或过滤。')


def _panel_current_lyric_text(panel):
    """Best-effort read of the lyric text currently loaded in the main panel."""
    for attr in ('text_input', 'lyric_text_input', 'lyric_input', 'lrc_text_input'):
        widget = getattr(panel, attr, None)
        getter = getattr(widget, 'toPlainText', None)
        if callable(getter):
            try:
                text = str(getter() or '')
                if text.strip():
                    return text
            except Exception:
                pass
    for attr in ('_current_lrc_text', 'current_lyric_text', 'last_lyric_text',
                 '_lyric_text', '_current_lyrics'):
        value = getattr(panel, attr, None)
        if isinstance(value, str) and value.strip():
            return value
    return ''


def _refresh_panel_lyrics_for_vocalizations(panel):
    """Gently reparse/re-render the already loaded lyric; skip when unsupported."""
    try:
        text = _panel_current_lyric_text(panel)
        if not text:
            return False
        window = getattr(panel, 'lyric_window', None)
        upgrade = getattr(window, 'upgrade_lyric_timeline_preserve_visual', None)
        if callable(upgrade):
            try:
                upgrade(text)
                return True
            except Exception as exc:
                log('语气词/和声刷新精准时间轴失败', exc=exc)
        for name in ('refresh_lyric_display', 'refresh_lyrics',
                     '_refresh_lyric_display', 'reparse_lyrics'):
            method = getattr(panel, name, None)
            if not callable(method):
                continue
            try:
                try:
                    method(text)
                except TypeError:
                    method()
                return True
            except Exception as exc:
                log('语气词/和声刷新歌词失败', detail='method=%s' % name, exc=exc)
        launch = getattr(panel, '_launch_current_lyrics', None)
        if callable(launch):
            try:
                try:
                    launch(start_delay=0)
                except TypeError:
                    launch()
                return True
            except Exception as exc:
                log('语气词/和声重启歌词渲染失败', exc=exc)
    except Exception as exc:
        log('语气词/和声刷新主面板失败', exc=exc)
    return False


def _refresh_splayer_lyrics_for_vocalizations():
    """Ask the live SPlayer bridge to reformat/refetch its cached lyric."""
    try:
        with _SPLAYER['lock']:
            bridge = _SPLAYER.get('bridge')
        if bridge is None:
            return False
        try:
            if not bridge.is_online():
                return False
        except Exception:
            return False
        refresh = getattr(bridge, 'refresh_lyrics', None)
        if callable(refresh):
            refresh()
            return True
        # Tolerant fallback for an older bridge instance.
        lock = getattr(bridge, '_lock', None)
        if lock is not None:
            with lock:
                for attr, value in (('_lyric', None), ('_lyric_track', ''),
                                    ('_lyric_attempted', '')):
                    try:
                        setattr(bridge, attr, value)
                    except Exception:
                        pass
        notify = getattr(bridge, 'notify', None)
        if callable(notify):
            notify('lyrics')
        return True
    except Exception as exc:
        log('SPlayer直连语气词/和声刷新失败', exc=exc)
        return False


def _install_vocalizations_ui(panel):
    """Insert the 显示语气词/和声 checkbox into the 播放与显示 card."""
    if panel is None:
        return False
    try:
        if getattr(panel, '_ext_show_vocalizations_check', None) is not None:
            return True
    except Exception:
        pass
    anchor = None
    anchor_name = ''
    for name in ('intro_display_combo', 'provider_idle_tail_spin',
                 'precise_tracking_check'):
        candidate = getattr(panel, name, None)
        if candidate is not None:
            anchor = candidate
            anchor_name = name
            break
    if anchor is None:
        log('语气词/和声开关未安装', detail='anchor=intro/provider-tail/precise missing')
        return False
    try:
        q = _qt()
        Widgets = q['QtWidgets']
        if Widgets.QApplication.instance() is None:
            return False
        check = Widgets.QCheckBox('显示语气词/和声')
        check.setObjectName('extShowVocalizationsCheck')
        check.setChecked(show_vocalizations_enabled())
        check.setToolTip(_VOCALIZATIONS_TOOLTIP)
    except Exception as exc:
        log('创建语气词/和声开关失败', exc=exc)
        return False

    def _toggled(state):
        enabled = bool(state)
        try:
            save_ext_settings({'show_vocalizations': {'enabled': enabled}})
            note = ''
        except Exception as exc:
            note = '（仅本次生效，请检查 ext_settings.json）'
            # The UI must still match the user's choice for this session even if
            # the config file is temporarily unwritable.
            _set_vocalizations_cache(enabled)
            log('语气词/和声设置保存失败', exc=exc)
        _refresh_splayer_lyrics_for_vocalizations()
        _refresh_panel_lyrics_for_vocalizations(panel)
        try:
            panel.status.setText('状态：显示语气词/和声%s' % (
                '已开启' if enabled else '已关闭') + note)
        except Exception:
            pass
        log('显示语气词/和声已切换', detail='enabled=%d' % (1 if enabled else 0))

    try:
        check.toggled.connect(_safe_slot(_toggled))
    except Exception as exc:
        log('绑定语气词/和声开关失败', exc=exc)
        return False
    if not _insert_after(anchor, [check]):
        log('插入语气词/和声开关失败', detail='anchor=%s | reason=no-layout' % anchor_name)
        return False
    try:
        panel._ext_show_vocalizations_check = check
    except Exception:
        pass
    _STATE['vocalizations_ui'] = True
    log('显示语气词/和声开关已安装', detail='anchor=%s | %s' % (
        anchor_name, '已开启' if show_vocalizations_enabled() else '关闭'))
    return True


def _random_cfg(kind):
    data = load_ext_settings()
    return dict(data.get('random_color' if kind == 'color' else 'random_font') or {})


def random_scope_summary():
    data = load_ext_settings()
    labels = dict(RANDOM_COLOR_SCOPES), dict(RANDOM_FONT_SCOPES)
    color, font = data['random_color'], data['random_font']
    return '颜色=%s | 字体=%s' % (
        labels[0].get(color.get('scope'), color.get('scope')),
        labels[1].get(font.get('scope'), font.get('scope')))


def _range_pair(value, default, lo=0, hi=359):
    try:
        a, b = int(value[0]), int(value[1])
    except Exception:
        a, b = default
    a = max(lo, min(hi, a))
    b = max(lo, min(hi, b))
    if a > b:
        a, b = b, a
    return float(a), float(b)


def _color_ranges(cfg, panel):
    """(hue_range, sat_range, val_range) in degrees, percent, percent."""
    scope = str((cfg or {}).get('scope') or 'safe')
    if scope == 'warm':
        return random.choice(((0.0, 45.0), (320.0, 359.0))), (45.0, 100.0), (70.0, 100.0)
    if scope == 'cool':
        return (172.0, 268.0), (35.0, 95.0), (65.0, 100.0)
    if scope == 'muted':
        return (0.0, 359.0), (8.0, 35.0), (80.0, 96.0)
    if scope == 'vivid':
        return (0.0, 359.0), (85.0, 100.0), (85.0, 100.0)
    if scope == 'hue':
        base = None
        try:
            color = getattr(panel, 'current_color', None)
            hue = int(color.hue()) if color is not None else -1
            if hue >= 0:
                base = float(hue)
        except Exception:
            base = None
        if base is None:
            base = float(_as_int((cfg or {}).get('hue_base'), 210) % 360)
        span = float(max(3, _as_int((cfg or {}).get('hue_span'), 20)))
        return (base - span, base + span), (50.0, 100.0), (70.0, 100.0)
    if scope == 'custom':
        return (_range_pair((cfg or {}).get('custom_hue'), (0, 359), 0, 359),
                _range_pair((cfg or {}).get('custom_sat'), (10, 100), 0, 100),
                _range_pair((cfg or {}).get('custom_val'), (55, 100), 0, 100))
    if scope == 'full':
        if bool((cfg or {}).get('strict_full')):
            return (0.0, 359.0), (0.0, 100.0), (0.0, 100.0)
        return (0.0, 359.0), (20.0, 100.0), (45.0, 100.0)
    return None


def pick_random_color(panel, cfg):
    """Return '#rrggbb' for a bounded/full scope, or '' when the safe palette applies."""
    ranges = _color_ranges(cfg, panel)
    if ranges is None:
        return ''
    (h0, h1), (s0, s1), (v0, v1) = ranges
    hue = random.uniform(h0, h1) % 360.0
    sat = random.uniform(min(s0, s1), max(s0, s1)) / 100.0
    val = random.uniform(min(v0, v1), max(v0, v1)) / 100.0
    q = _qt()
    color = q['QtGui'].QColor.fromHsvF(hue / 360.0, max(0.0, min(1.0, sat)),
                                       max(0.0, min(1.0, val)))
    if not color.isValid():
        return ''
    return str(color.name())


def _installed_families():
    q = _qt()
    try:
        return [str(x) for x in q['QtGui'].QFontDatabase().families() if str(x).strip()]
    except Exception:
        return []


def _family_denied(name):
    low = str(name or '').lower()
    return any(token in low for token in _COLOR_DENY_SUBSTRINGS)


def _pick_full_random_family(panel):
    families = [f for f in _installed_families() if not _family_denied(f)]
    if not families:
        return ''
    last = str(getattr(panel, '_last_random_font', '') or '')
    pool = [f for f in families if f != last] or families
    return str(random.choice(pool))


def _pick_from_chosen_families(panel, chosen):
    available = _installed_families()
    lookup = {_clean(f): f for f in available}
    resolved = []
    for name in list(chosen or []):
        hit = lookup.get(_clean(name))
        if hit and hit not in resolved:
            resolved.append(hit)
    if not resolved:
        return ''
    last = str(getattr(panel, '_last_random_font', '') or '')
    pool = [f for f in resolved if f != last] or resolved
    return str(random.choice(pool))


def _pick_named_font():
    rows = [r for r in load_named_fonts() if str(r.get('family') or '').strip()]
    if not rows:
        return None
    return dict(random.choice(rows))


def _named_font_by_family(family):
    target = _clean(family)
    for rec in load_named_fonts():
        if _clean(rec.get('family')) == target:
            return rec
    return None


def _make_random_color(original):
    def _ext(self):
        cfg = _random_cfg('color')
        picked = ''
        try:
            picked = pick_random_color(self, cfg)
        except Exception as exc:
            log('随机颜色范围失败', detail='scope=%s' % cfg.get('scope'), exc=exc)
        if picked:
            self._last_random_color = picked
            log('随机颜色', detail='scope=%s | color=%s' % (cfg.get('scope'), picked))
            return picked
        return original(self)
    return _ext


def _make_random_font(original):
    def _ext(self):
        cfg = _random_cfg('font')
        scope = str(cfg.get('scope') or 'safe')
        family = ''
        try:
            if scope == 'full':
                family = _pick_full_random_family(self)
            elif scope == 'named':
                rec = _pick_named_font()
                family = str((rec or {}).get('family') or '')
            elif scope == 'picked':
                family = _pick_from_chosen_families(self, cfg.get('families') or [])
        except Exception as exc:
            log('随机字体范围失败', detail='scope=%s' % scope, exc=exc)
        if family:
            self._last_random_font = family
            log('随机字体', detail='scope=%s | family=%s' % (scope, family))
            return family
        if scope != 'safe':
            log('随机字体范围回退', detail='scope=%s | reason=no-candidate' % scope)
        return original(self)
    return _ext


def _make_random_style(original):
    def _ext(self, song, artist=''):
        style = original(self, song, artist)
        try:
            _LINE_SIZE_TRACK['song'] = str(song or '')
            _LINE_SIZE_TRACK['identity'] = str(self._track_identity(song, artist) or '')
        except Exception:
            pass
        try:
            prefetch_lyric(self, song, artist)
        except Exception as exc:
            log('歌词预取调度失败', exc=exc)
        try:
            cfg = _random_cfg('font')
            if (str(cfg.get('scope') or 'safe') == 'named'
                    and isinstance(style, dict) and style.get('font_family')):
                rec = _named_font_by_family(style.get('font_family'))
                if rec:
                    style['font_bold'] = bool(rec.get('bold', True))
                    style['font_italic'] = bool(rec.get('italic', False))
                    self._random_song_style = dict(style)
                    log('随机字体命名字体属性', detail='name=%s | bold=%d | italic=%d' % (
                        rec.get('name') or '', 1 if style['font_bold'] else 0,
                        1 if style['font_italic'] else 0))
        except Exception as exc:
            log('随机字体命名字体属性失败', exc=exc)
        return style
    return _ext


def _patch_random_scopes(control_panel):
    original_color = getattr(control_panel, '_safe_random_color', None)
    original_font = getattr(control_panel, '_safe_random_font_for_current_lyrics', None)
    original_style = getattr(control_panel, '_ensure_random_style_for_track', None)
    if not callable(original_color) or not callable(original_font):
        log('随机范围未安装', detail='_safe_random_color/_safe_random_font_for_current_lyrics missing')
        return False
    control_panel._safe_random_color = _make_random_color(original_color)
    control_panel._safe_random_font_for_current_lyrics = _make_random_font(original_font)
    if callable(original_style):
        control_panel._ensure_random_style_for_track = _make_random_style(original_style)
    _STATE['random_patch'] = True
    log('随机范围已安装', detail='%s | settings=%s' % (random_scope_summary(), ext_settings_path()))
    return True


# --------------------------------------------------------------------------------------
# random scope: UI
# --------------------------------------------------------------------------------------
def random_scope_dialog(panel):
    q = _qt()
    Widgets = q['QtWidgets']
    Qt = q['Qt']
    QtGui = q['QtGui']
    data = load_ext_settings()
    color = dict(data['random_color'])
    font = dict(data['random_font'])

    dlg = Widgets.QDialog(panel)
    dlg.setWindowTitle('随机范围 · 颜色与字体')
    dlg.setMinimumSize(660, 560)
    lay = Widgets.QVBoxLayout(dlg)
    hint = Widgets.QLabel(
        '控制「每首歌安全随机颜色 / 字体」到底从多大范围里抽。'
        '每首歌只在确认切歌时抽一次，单曲循环不会反复换。')
    hint.setWordWrap(True)
    lay.addWidget(hint)

    color_box = Widgets.QGroupBox('随机颜色范围') if hasattr(Widgets, 'QGroupBox') else None
    if color_box is None:
        holder = Widgets.QFrame()
        holder.setFrameShape(Widgets.QFrame.StyledPanel)
        color_box = holder
        holder_lay = Widgets.QVBoxLayout(holder)
        holder_lay.addWidget(Widgets.QLabel('随机颜色范围'))
    else:
        holder_lay = Widgets.QVBoxLayout(color_box)
    lay.addWidget(color_box)

    color_scope = Widgets.QComboBox()
    for key, label in RANDOM_COLOR_SCOPES:
        color_scope.addItem(label, key)
    idx = color_scope.findData(color.get('scope') or 'safe')
    color_scope.setCurrentIndex(max(0, idx))
    holder_lay.addWidget(color_scope)

    custom_row = Widgets.QHBoxLayout()
    custom_spins = {}
    for key, label, lo, hi, default in (
        ('custom_hue', '色相', 0, 359, (0, 359)),
        ('custom_sat', '饱和', 0, 100, (10, 100)),
        ('custom_val', '明度', 0, 100, (55, 100)),
    ):
        custom_row.addWidget(Widgets.QLabel(label))
        pair = color.get(key) or list(default)
        spin_a = Widgets.QSpinBox(); spin_a.setRange(lo, hi); spin_a.setValue(int(pair[0]))
        spin_b = Widgets.QSpinBox(); spin_b.setRange(lo, hi); spin_b.setValue(int(pair[1]))
        custom_row.addWidget(spin_a); custom_row.addWidget(Widgets.QLabel('~')); custom_row.addWidget(spin_b)
        custom_spins[key] = (spin_a, spin_b)
    custom_row.addStretch()
    holder_lay.addLayout(custom_row)

    strict_check = Widgets.QCheckBox('“完全随机”时不做可读性下限（可能出现很暗的字）')
    strict_check.setChecked(bool(color.get('strict_full')))
    holder_lay.addWidget(strict_check)

    preview_row = Widgets.QHBoxLayout()
    chips = []
    for _ in range(8):
        chip = Widgets.QLabel()
        chip.setFixedSize(30, 22)
        chip.setStyleSheet('border-radius:4px; background:#222;')
        preview_row.addWidget(chip)
        chips.append(chip)
    preview_btn = Widgets.QPushButton('抽 8 个看看')
    preview_row.addWidget(preview_btn)
    preview_row.addStretch()
    holder_lay.addLayout(preview_row)

    font_holder = Widgets.QFrame()
    font_holder.setFrameShape(Widgets.QFrame.StyledPanel)
    font_lay = Widgets.QVBoxLayout(font_holder)
    font_lay.addWidget(Widgets.QLabel('随机字体范围'))
    lay.addWidget(font_holder)
    font_scope = Widgets.QComboBox()
    for key, label in RANDOM_FONT_SCOPES:
        font_scope.addItem(label, key)
    idx = font_scope.findData(font.get('scope') or 'safe')
    font_scope.setCurrentIndex(max(0, idx))
    font_lay.addWidget(font_scope)

    filter_row = Widgets.QHBoxLayout()
    filter_row.addWidget(Widgets.QLabel('搜索字体'))
    filter_edit = Widgets.QLineEdit()
    filter_row.addWidget(filter_edit, 1)
    font_lay.addLayout(filter_row)

    family_list = Widgets.QListWidget()
    family_list.setSelectionMode(Widgets.QAbstractItemView.NoSelection)
    chosen = {_clean(x) for x in (font.get('families') or [])}
    families = _installed_families()
    for name in families:
        item = Widgets.QListWidgetItem(name)
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(Qt.Checked if _clean(name) in chosen else Qt.Unchecked)
        family_list.addItem(item)
    font_lay.addWidget(family_list, 1)

    font_preview = Widgets.QLabel('随机字体预览')
    font_preview.setMinimumHeight(34)
    font_lay.addWidget(font_preview)
    font_preview_btn = Widgets.QPushButton('抽 3 个看看')
    font_lay.addWidget(font_preview_btn)

    def color_scope_changed(*_a):
        custom_on = color_scope.currentData() == 'custom'
        for pair in custom_spins.values():
            for spin in pair:
                spin.setEnabled(custom_on)
        strict_check.setEnabled(color_scope.currentData() == 'full')

    def font_scope_changed(*_a):
        picked_on = font_scope.currentData() == 'picked'
        family_list.setEnabled(picked_on)
        filter_edit.setEnabled(picked_on)

    def refresh_color_preview():
        cfg = dict(color)
        cfg['scope'] = str(color_scope.currentData() or 'safe')
        cfg['strict_full'] = bool(strict_check.isChecked())
        for key, pair in custom_spins.items():
            cfg[key] = [pair[0].value(), pair[1].value()]
        for chip in chips:
            hex_value = ''
            if cfg['scope'] == 'safe':
                palette = _G.get('SAFE_RANDOM_COLORS') or ()
                if palette:
                    hex_value = str(random.choice(list(palette)))
            if not hex_value:
                hex_value = pick_random_color(panel, cfg)
            chip.setStyleSheet('border-radius:4px; background:%s;' % (hex_value or '#333'))

    def refresh_font_preview():
        scope = str(font_scope.currentData() or 'safe')
        picks = []
        if scope == 'named':
            rows = load_named_fonts()
            picks = [str((r or {}).get('family') or '') for r in random.sample(rows, min(3, len(rows)))] \
                if rows else []
        elif scope == 'picked':
            checks = []
            for i in range(family_list.count()):
                item = family_list.item(i)
                if item.checkState() == Qt.Checked:
                    checks.append(item.text())
            picks = random.sample(checks, min(3, len(checks))) if checks else []
        elif scope == 'full':
            picks = [_pick_full_random_family(panel) for _ in range(3)]
        if not picks:
            font_preview.setText('（安全随机：由程序按歌词脚本挑可读字体）')
            return
        font_preview.setText('   '.join('%s · 歌词示例' % p for p in picks))
        try:
            font_preview.setStyleSheet('font-family:"%s"; font-size:16px;' % picks[0].replace('"', ''))
        except Exception:
            pass

    color_scope.currentIndexChanged.connect(_safe_slot(color_scope_changed))
    font_scope.currentIndexChanged.connect(_safe_slot(font_scope_changed))
    preview_btn.clicked.connect(_safe_slot(refresh_color_preview))
    font_preview_btn.clicked.connect(_safe_slot(refresh_font_preview))
    filter_edit.textChanged.connect(_safe_slot(lambda text: (
        [family_list.item(i).setHidden(
            bool(str(text or '').strip())
            and str(text).lower() not in family_list.item(i).text().lower())
         for i in range(family_list.count())])))

    buttons = Widgets.QHBoxLayout()
    reset_btn = Widgets.QPushButton('恢复默认')
    save_btn = Widgets.QPushButton('保存')
    cancel_btn = Widgets.QPushButton('取消')
    buttons.addWidget(reset_btn)
    buttons.addStretch()
    buttons.addWidget(cancel_btn)
    buttons.addWidget(save_btn)
    lay.addLayout(buttons)

    def do_reset():
        color.clear(); color.update(_default_random_color_cfg())
        font.clear(); font.update(_default_random_font_cfg())
        color_scope.setCurrentIndex(max(0, color_scope.findData('safe')))
        font_scope.setCurrentIndex(max(0, font_scope.findData('safe')))
        strict_check.setChecked(False)
        for key, pair in custom_spins.items():
            defaults = _default_random_color_cfg()[key]
            pair[0].setValue(int(defaults[0])); pair[1].setValue(int(defaults[1]))
        for i in range(family_list.count()):
            family_list.item(i).setCheckState(Qt.Unchecked)
        refresh_color_preview(); refresh_font_preview()

    def do_save():
        new_color = dict(color)
        new_color['scope'] = str(color_scope.currentData() or 'safe')
        new_color['strict_full'] = bool(strict_check.isChecked())
        for key, pair in custom_spins.items():
            new_color[key] = [int(pair[0].value()), int(pair[1].value())]
        chosen_families = []
        if font_scope.currentData() == 'picked':
            for i in range(family_list.count()):
                item = family_list.item(i)
                if item.checkState() == Qt.Checked:
                    chosen_families.append(item.text())
        new_font = dict(font)
        new_font['scope'] = str(font_scope.currentData() or 'safe')
        new_font['families'] = chosen_families
        if not _save_ui_settings(panel, '随机范围', {'random_color': new_color, 'random_font': new_font},
                                 dialog=dlg):
            return
        log('随机范围已保存', detail='color=%s | font=%s | picked=%d' % (
            new_color['scope'], new_font['scope'], len(chosen_families)))
        try:
            panel.status.setText('状态：随机范围已保存（%s）' % random_scope_summary())
        except Exception:
            pass
        dlg.accept()

    reset_btn.clicked.connect(_safe_slot(do_reset))
    save_btn.clicked.connect(_safe_slot(do_save))
    cancel_btn.clicked.connect(dlg.accept)
    color_scope_changed(); font_scope_changed()
    try:
        refresh_color_preview()
    except Exception as exc:
        log('随机颜色预览失败', exc=exc)
    try:
        refresh_font_preview()
    except Exception as exc:
        log('随机字体预览失败', exc=exc)
    return dlg.exec_()


def _open_random_scope(panel):
    try:
        random_scope_dialog(panel)
    except Exception as exc:
        log('随机范围窗口失败', exc=exc)
        try:
            q = _qt()
            q['QtWidgets'].QMessageBox.warning(panel, '随机范围', '打开失败：%r' % (exc,))
        except Exception:
            pass


def _install_random_scope_ui(panel):
    if getattr(panel, '_ext_random_scope_btn', None) is not None:
        return True
    anchor = getattr(panel, 'random_color_check', None) or getattr(panel, 'random_font_check', None)
    if anchor is None:
        return False
    layout = _layout_containing(anchor)
    if layout is None:
        return False
    q = _qt()
    Widgets = q['QtWidgets']
    btn = Widgets.QPushButton('随机范围…')
    btn.setObjectName('extRandomScopeButton')
    btn.setToolTip('指定随机颜色 / 字体的抽取范围：完全随机、同色系、冷暖色、低/高饱和、命名字体库或指定字体')
    btn.clicked.connect(_safe_slot(lambda _checked=False, p=panel: _open_random_scope(p)))
    panel._ext_random_scope_btn = btn
    if not _insert_widgets_near(anchor, [btn]):
        log('插入随机范围按钮失败', detail='anchor=random-scope-check | reason=no-layout')
        panel._ext_random_scope_btn = None
        return False
    _STATE['random_ui'] = True
    log('随机范围按钮已安装', detail='anchor=%s | settings=%s | %s' % (
        'random_color_check' if anchor is getattr(panel, 'random_color_check', None) else 'random_font_check',
        ext_settings_path(), random_scope_summary()))
    return True




# --------------------------------------------------------------------------------------
# per-line font size range with random pick inside the range
# --------------------------------------------------------------------------------------
LINE_SIZE_MODES = (('absolute', '绝对字号（pt）'), ('relative', '相对当前字号（±%）'))
LINE_SIZE_DISTRIBUTIONS = (
    ('uniform', '均匀随机'),
    ('center', '中间多、两端少'),
    ('edges', '两端多、中间少'),
)
LINE_SIZE_MIN_PT = 6
LINE_SIZE_MAX_PT = 300
_LINE_SIZE_CACHE = {}
_LINE_SIZE_TRACK = {'identity': '', 'song': ''}
_LINE_SIZE_CFG = {'stamp': None, 'value': None}
_EXT_PANEL = {'ref': None}


def _default_line_size_cfg():
    return {
        'enabled': False,
        'mode': 'relative',
        'min_pt': 18, 'max_pt': 40,
        'delta_pct': 25,
        'distribution': 'uniform',
        'tracks': {},
    }


def line_size_cfg():
    """Cached settings; re-read only when ext_settings.json changes."""
    # The settings cache publishes a generation on every detected/written change,
    # so this no longer needs its own stat (and a same-second rewrite is seen).
    stamp = _settings_generation()
    if _LINE_SIZE_CFG['value'] is not None and _LINE_SIZE_CFG['stamp'] == stamp:
        return _LINE_SIZE_CFG['value']
    try:
        cfg = dict(load_ext_settings().get('line_size') or _default_line_size_cfg())
    except Exception:
        cfg = _default_line_size_cfg()
    _LINE_SIZE_CFG['stamp'] = stamp
    _LINE_SIZE_CFG['value'] = cfg
    return cfg


def _line_size_track_keys(identity, song):
    keys = []
    identity = _clean(identity)
    song = _clean(song)
    if identity:
        keys.append(identity)
    if song and song not in keys:
        keys.append(song)
    return keys


def line_size_overrides_for(identity, song, cfg=None):
    cfg = cfg or line_size_cfg()
    tracks = cfg.get('tracks') if isinstance(cfg.get('tracks'), dict) else {}
    for key in _line_size_track_keys(identity, song):
        row = tracks.get(key)
        if isinstance(row, dict):
            return row
    return {}


def _clamp_pt(value):
    try:
        return max(LINE_SIZE_MIN_PT, min(LINE_SIZE_MAX_PT, int(round(float(value)))))
    except Exception:
        return 0


def _pick_line_size(lo, hi, distribution):
    lo = _clamp_pt(lo)
    hi = _clamp_pt(hi)
    if not lo and not hi:
        return 0
    if not lo:
        lo = hi
    if not hi or hi < lo:
        hi = lo
    if lo == hi:
        return lo
    dist = str(distribution or 'uniform')
    try:
        if dist == 'center':
            mid = (lo + hi) / 2.0
            return _clamp_pt(random.triangular(lo, hi, mid))
        if dist == 'edges':
            span = max(1, int(round((hi - lo) * 0.25)))
            if random.random() < 0.5:
                return random.randint(lo, min(hi, lo + span))
            return random.randint(max(lo, hi - span), hi)
    except Exception:
        pass
    return random.randint(lo, hi)


def _line_size_range_for(window, cfg):
    """Resolve (lo, hi, source) for the line currently being placed."""
    line_index = -1
    try:
        line_index = int(getattr(window, 'displayed_line_index', -1))
    except Exception:
        line_index = -1
    identity = str(_LINE_SIZE_TRACK.get('identity') or '')
    song = str(_LINE_SIZE_TRACK.get('song') or '')
    overrides = line_size_overrides_for(identity, song, cfg)
    row = overrides.get(str(line_index)) if line_index >= 0 else None
    if isinstance(row, (list, tuple)) and len(row) >= 2:
        lo, hi = _clamp_pt(row[0]), _clamp_pt(row[1])
        if lo and hi:
            return lo, hi, 'line'
    base_pt = 0
    try:
        base_font = getattr(window, '_h51_base_font', None) or getattr(window, 'font', None)
        base_pt = int(base_font.pointSize()) if base_font is not None else 0
    except Exception:
        base_pt = 0
    if str(cfg.get('mode') or 'relative') == 'relative':
        pct = max(0, min(90, _as_int(cfg.get('delta_pct'), 25)))
        if base_pt <= 0:
            base_pt = max(LINE_SIZE_MIN_PT, min(LINE_SIZE_MAX_PT, _as_int(cfg.get('min_pt'), 18)))
        lo = base_pt * (100 - pct) / 100.0
        hi = base_pt * (100 + pct) / 100.0
        return _clamp_pt(lo), _clamp_pt(hi), 'relative'
    lo = _clamp_pt(cfg.get('min_pt'))
    hi = _clamp_pt(cfg.get('max_pt'))
    return lo, hi, 'absolute'


def _line_size_pick(window, cfg):
    lo, hi, source = _line_size_range_for(window, cfg)
    if not lo and not hi:
        return 0, 0, 0, ''
    try:
        line_index = int(getattr(window, 'displayed_line_index', -1))
    except Exception:
        line_index = -1
    text = str(getattr(window, 'full_text', '') or '')
    key = (_clean(_LINE_SIZE_TRACK.get('identity') or ''), line_index, text, lo, hi,
           str(cfg.get('distribution') or 'uniform'))
    size = _LINE_SIZE_CACHE.get(key)
    if size is None:
        size = _pick_line_size(lo, hi, cfg.get('distribution'))
        _LINE_SIZE_CACHE[key] = int(size)
        if len(_LINE_SIZE_CACHE) > 1024:
            for old in list(_LINE_SIZE_CACHE.keys())[:256]:
                _LINE_SIZE_CACHE.pop(old, None)
    return int(size), lo, hi, source


def restore_line_size_defaults(window):
    """Put the app's own per-line size policy back after our range is switched off."""
    panel = _deref(_EXT_PANEL.get('ref'))
    if panel is None or window is None:
        return False
    try:
        check = getattr(panel, 'h51_size_range_check', None)
        enabled = bool(check.isChecked()) if check is not None else False
        window._h51_size_range_enabled = enabled
        if enabled:
            lo_widget = getattr(panel, 'h51_size_min', None)
            hi_widget = getattr(panel, 'h51_size_max', None)
            if lo_widget is not None and hi_widget is not None:
                window._h51_font_min_pt = int(lo_widget.value())
                window._h51_font_max_pt = int(hi_widget.value())
        return True
    except Exception as exc:
        log('每行字号恢复默认失败', exc=exc)
        return False


def apply_line_size_to_window(window, cfg=None, force=False):
    """Drive the app's own per-line typography with our size decision."""
    cfg = cfg or line_size_cfg()
    if not cfg.get('enabled'):
        restore_line_size_defaults(window)
        return False
    size, lo, hi, source = _line_size_pick(window, cfg)
    if not size:
        return False
    try:
        window._h51_size_range_enabled = True
        window._h51_font_min_pt = int(size)
        window._h51_font_max_pt = int(size)
        if force:
            window._h51_line_style_token = None
        return True
    except Exception as exc:
        log('每行字号范围应用失败', exc=exc)
        return False


def _make_prepare_typography(original):
    return _typography_prepare(original)


def _patch_line_size(g):
    original = g.get('_h51_prepare_line_typography')
    if not callable(original):
        log('每行字号范围未安装', detail='_h51_prepare_line_typography missing')
        return False
    g['_h51_prepare_line_typography'] = _make_prepare_typography(original)
    _STATE['line_size_patch'] = True
    log('每行字号范围已安装', detail='sizes=%s | settings=%s' % (
        line_size_summary(), ext_settings_path()))
    return True


def line_size_summary():
    cfg = line_size_cfg()
    if not cfg.get('enabled'):
        return '关闭'
    if str(cfg.get('mode')) == 'relative':
        span = '当前字号 ±%d%%' % _as_int(cfg.get('delta_pct'), 25)
    else:
        span = '%d–%d pt' % (_as_int(cfg.get('min_pt'), 18), _as_int(cfg.get('max_pt'), 40))
    label = dict(LINE_SIZE_DISTRIBUTIONS).get(str(cfg.get('distribution')), '')
    return '%s，%s，%s' % (span, label, '带每行单独设置' if cfg.get('tracks') else '全局统一')


# --------------------------------------------------------------------------------------
# per-line font size: UI
# --------------------------------------------------------------------------------------
def _loaded_lyric_lines(panel):
    """[(index, text)] of the track currently loaded in the panel."""
    rows = []
    for holder in (getattr(panel, 'lyric_window', None),):
        timeline = getattr(holder, 'lyric_timeline', None) if holder is not None else None
        if isinstance(timeline, (list, tuple)) and timeline:
            for i, item in enumerate(timeline):
                try:
                    text = str(item[1] if isinstance(item, (list, tuple)) and len(item) > 1 else '')
                except Exception:
                    text = ''
                rows.append((i, text))
            return rows
    return rows


def _current_track_identity(panel):
    song = str(getattr(panel, '_loaded_song', '') or '')
    artist = str(getattr(panel, '_loaded_artist', '') or '')
    identity = ''
    try:
        identity = str(panel._track_identity(song, artist) or '')
    except Exception:
        identity = ''
    if not identity and song:
        identity = '%s|%s' % (_clean(song), _clean(artist))
    return identity, song


def line_size_dialog(panel):
    return typography_hierarchy_dialog(panel, 0)


def _open_line_size(panel):
    try:
        line_size_dialog(panel)
    except Exception as exc:
        log('每行字号窗口失败', exc=exc)
        try:
            q = _qt()
            q['QtWidgets'].QMessageBox.warning(panel, '每行字号范围', '打开失败：%r' % (exc,))
        except Exception:
            pass


# --------------------------------------------------------------------------------------
# lyric prefetch + L1 cache (cut the first-line latency after a track switch)
# --------------------------------------------------------------------------------------
_SEARCH_LOCK = threading.RLock()
_L1_CACHE = {}
_L1_TTL_SEC = 1800.0
_L1_MAX = 160
_PREFETCH = {}
_PREFETCH_GENERATION = 0
_SPEED = {'hits': 0, 'cold': 0, 'last_ms': 0.0}


def _search_key(song, artist, source, trans_only, track_id=None, precise=True,
                locked=False, require_pair=False):
    order = tuple(mixed_priority(source)) if mixed_enabled() else ()
    return (_clean(song), _clean(artist), str(source or ''), bool(trans_only),
            '' if track_id is None else str(track_id).strip(), bool(precise),
            bool(locked), bool(require_pair), order)


def _qq_duration_matches(want, have):
    # src137 checks the returned candidate duration before accepting a QQ result.
    return want <= 0 or (have > 0 and abs(want - have) <= max(3500, int(max(want, have) * 0.025)))


def _l1_get(key, duration_ms=0, *, restore_meta=False):
    with _SEARCH_LOCK:
        row = _L1_CACHE.get(key)
        if not row:
            return None
        stamp, lyric, duration, meta = row
        if time.monotonic() - stamp > _L1_TTL_SEC:
            _L1_CACHE.pop(key, None)
            return None
    want = int(duration_ms or 0)
    have = int(duration or 0)
    if key[2] == 'QQ音乐':
        if not _qq_duration_matches(want, have):
            return None
    elif want > 0 and have > 0:
        tol = max(3500, int(want * 0.03))
        if abs(have - want) > tol:
            return None
    if restore_meta:
        # Only restore accepted hits. A prefetch probe must not affect its caller.
        setter = getattr(_G.get('LyricSearchEngine'), '_set_provider_meta', None)
        if callable(setter):
            try:
                setter(**copy.deepcopy(meta))  # Empty snapshots clear stale state too.
            except Exception as exc:
                log('歌词缓存元数据恢复失败', exc=exc)
                return None
    return lyric, duration


def _l1_put(key, lyric, duration):
    if not str(lyric or '').strip():
        return
    getter = getattr(_G.get('LyricSearchEngine'), 'last_provider_meta', None)
    try:
        meta = copy.deepcopy(dict(getter() or {})) if callable(getter) else {}
    except Exception as exc:
        log('歌词缓存元数据读取失败', exc=exc)
        return
    with _SEARCH_LOCK:
        _L1_CACHE[key] = (time.monotonic(), lyric, int(duration or 0), meta)
        if len(_L1_CACHE) > _L1_MAX:
            for old in list(_L1_CACHE.keys())[:32]:
                _L1_CACHE.pop(old, None)


def _panel_search_context(panel):
    """Snapshot the same options as the host on the panel thread."""
    source = '网易云'
    trans_only = False
    try:
        combo = getattr(panel, 'source_combo', None)
        if combo is not None and combo.currentText():
            source = combo.currentText()
    except Exception:
        pass
    try:
        check = getattr(panel, 'trans_check', None)
        if check is not None:
            trans_only = bool(check.isChecked())
    except Exception:
        pass
    try:
        precise = bool(panel.precise_tracking_check.isChecked())
    except Exception:
        precise = True
    require_pair = not trans_only and getattr(panel, '_h95f5_bilingual_mode', 'original') == 'bilingual'
    return source, trans_only, precise, require_pair


PREFETCH_ENABLED = True


def prefetch_lyric(panel, song, artist):
    """Warm the cache as soon as a track change is detected (runs off the GUI thread)."""
    # Unidentified prefetch cannot safely select a mixed version or a direct stream.
    if not PREFETCH_ENABLED or _SPLAYER.get('takeover_active'):
        return False
    song = str(song or '').strip()
    artist = str(artist or '').strip()
    if not song:
        return False
    original = _G.get('_EXT_ORIGINAL_SEARCH')
    if not callable(original):
        return False
    source, trans_only, precise, require_pair = _panel_search_context(panel)
    # A title/artist notification cannot establish a provider-specific ID.
    key = _search_key(song, artist, source, trans_only, precise=precise, require_pair=require_pair)
    if key[-1] or _l1_get(key) is not None:
        return False
    with _SEARCH_LOCK:
        generation = _PREFETCH_GENERATION

    def _run():
        try:
            # The L1 hit test is cheap; the provider request itself must stay
            # outside _SEARCH_LOCK or it would serialise every other search.
            if _l1_get(key) is not None:
                return
            started = time.monotonic()
            try:
                result = _call_search_compat(
                    original, song, artist, source=source, trans_only=trans_only,
                    provider_track_id=None, provider_duration_ms=0,
                    prefer_precise=precise, provider_locked=False,
                    require_translation_pair=require_pair)
            except Exception as exc:
                log('歌词预取失败', detail='song=%s' % song, exc=exc)
                return
            pair = _pair_of(result)
            if str(pair[0] or '').strip():
                with _SEARCH_LOCK:
                    if generation != _PREFETCH_GENERATION:
                        return
                    _l1_put(key, pair[0], pair[1])
                log('歌词预取命中', detail='song=%s | artist=%s | source=%s | duration=%d | ms=%d' % (
                    song, artist, source, int(pair[1] or 0),
                    int((time.monotonic() - started) * 1000)))
        finally:
            with _SEARCH_LOCK:
                _PREFETCH.pop(key, None)

    thread = threading.Thread(target=_run, name='h96-prefetch', daemon=True)
    with _SEARCH_LOCK:
        if key in _PREFETCH or len(_PREFETCH) >= 2:
            return False
        _PREFETCH[key] = thread
    try:
        thread.start()
    except Exception as exc:
        with _SEARCH_LOCK:
            _PREFETCH.pop(key, None)
        log('歌词预取线程失败', exc=exc)
        return False
    return True


def wait_prefetch(key, timeout=2.5):
    """Block until an in-flight prefetch for this track finishes (bounded)."""
    with _SEARCH_LOCK:
        thread = _PREFETCH.get(key)
    if thread is None:
        return False
    try:
        thread.join(max(0.0, float(timeout)))
    except Exception:
        pass
    return not thread.is_alive()


# --------------------------------------------------------------------------------------
# mixed lyric sources: query every provider, compare, follow the user's priority
# --------------------------------------------------------------------------------------
MIXED_SOURCE_TAG = '混合词源'
_MIXED = {'panel': None, 'check': None}


def _mixed_priority_path():
    return os.path.join(_config_root(), 'mixed_priority.json')


def _write_mixed_priority(order):
    try:
        with open(_mixed_priority_path(), 'w', encoding='utf-8') as fh:
            json.dump({'priority': list(order)}, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        return True
    except Exception as exc:
        log('混合词源顺序写入失败', exc=exc)
        return False


def _mixed_normalize_order(order):
    """Keep the user's saved order, de-duplicated, with any missing source appended.

    1.13.4 rebuilt the list in the hard-coded default order (``known + extra`` where
    ``known`` was taken from the default order), so every saved order collapsed back to
    网易云 > QQ音乐 > 酷狗.  The picker then looked like it did nothing and the search
    always probed 网易云 first, no matter what the user selected.
    """
    providers = list(_provider_order_default())
    picked = []
    for name in order or []:
        name = str(name or '').strip()
        if name in providers and name not in picked:
            picked.append(name)
    for name in providers:
        if name not in picked:
            picked.append(name)
    return picked or providers


def mixed_cfg():
    # read the raw document through the shared cache: the merged loader is
    # version-sensitive and could drop newer sections, the raw mapping cannot.
    try:
        raw = _load_raw_settings()
        cfg = raw.get('mixed_source') if isinstance(raw.get('mixed_source'), dict) else {}
    except Exception:
        cfg = {}
    # a dedicated file wins: nothing else in the app writes it, so the order cannot be reset
    try:
        with open(_mixed_priority_path(), 'r', encoding='utf-8') as fh:
            side = json.load(fh)
        order = [str(x) for x in (side.get('priority') or []) if str(x).strip()]
        if order:
            cfg = dict(cfg)
            cfg['priority'] = order
    except Exception:
        pass
    merged = {'enabled': False, 'priority': list(_provider_order_default())}
    for key in ('enabled', 'priority'):
        if key in cfg:
            merged[key] = cfg[key]
    merged['priority'] = _mixed_normalize_order(merged.get('priority'))
    return merged


def _provider_order_default():
    order = []
    for name in ('网易云', 'QQ音乐', '酷狗'):
        order.append(name)
    return order


def mixed_enabled():
    return bool(mixed_cfg().get('enabled'))


def mixed_priority(primary=None):
    """The saved order is authoritative; the combo only fills in a missing entry."""
    order = list(mixed_cfg().get('priority') or _provider_order_default())
    primary = str(primary or '').strip()
    if primary and primary not in order:
        order.insert(0, primary)
    return order


def _mixed_bust_cache(reason='priority'):
    """Drops lyrics cached under the previous order so the new order is really probed."""
    try:
        with _SEARCH_LOCK:
            global _PREFETCH_GENERATION
            _PREFETCH_GENERATION += 1
            cleared = len(_L1_CACHE)
            _L1_CACHE.clear()
        if cleared:
            log('混合词源缓存已失效', detail='reason=%s | entries=%d' % (reason, cleared))
    except Exception as exc:
        log('混合词源缓存清理失败', exc=exc)


def _mixed_apply_live(panel, reason='priority'):
    """Re-fetch the already loaded track so an order change is visible immediately."""
    if not mixed_enabled():
        return False
    refetch = getattr(panel, '_refetch_loaded_track_for_mode_switch', None)
    if not callable(refetch):
        log('混合词源即时刷新跳过', detail='reason=no-refetch-hook')
        return False
    try:
        timer = getattr(_qt().get('QtCore'), 'QTimer', None)
        if timer is not None:
            timer.singleShot(0, _safe_slot(lambda: _mixed_run_refetch(refetch, reason)))
            return True
        _mixed_run_refetch(refetch, reason)
        return True
    except Exception as exc:
        log('混合词源即时刷新失败', detail='reason=%s' % reason, exc=exc)
        return False


def _mixed_run_refetch(refetch, reason):
    try:
        refetch('mixed-source-%s' % reason)
        log('混合词源已按新顺序刷新当前曲目', detail='reason=%s' % reason)
    except Exception as exc:
        log('混合词源即时刷新失败', detail='reason=%s' % reason, exc=exc)


def _mixed_try(original_search, song, artist, provider, trans_only, player_duration,
               prefer_precise, started, player_track_id=None, require_pair=False, *, source):
    """Return (lyric, duration, state) for one provider-locked probe."""
    if time.monotonic() - started > FAILOVER_BUDGET_SEC:
        return None, 0, 'budget'
    try:
        res = original_search(
            song, artist, provider, trans_only,
            provider_track_id=player_track_id if provider == source == '网易云' else None,
            provider_duration_ms=int(player_duration or 0),
            prefer_precise=prefer_precise,
            provider_locked=True,
            require_translation_pair=require_pair)
    except Exception as exc:
        log('混合词源候选异常', detail='song=%s | provider=%s' % (song, provider), exc=exc)
        return None, 0, 'error'
    lyric = _payload_of(res).strip()
    duration = _as_int(_pair_of(res)[1], 0)
    if not lyric:
        return None, 0, 'empty'
    if source == 'QQ音乐' and not _qq_duration_matches(player_duration, duration):
        # Try the next source. Never disguise a mismatch with the player's duration.
        return None, 0, 'duration'
    return lyric, duration, 'hit'


def _mixed_pick(hits, player_duration):
    """Duration-matching results win, otherwise the priority order decides."""
    if not hits:
        return None
    player_duration = int(player_duration or 0)
    if player_duration > 0:
        tol = max(3500, int(player_duration * 0.03))
        for row in hits:
            if row[2] > 0 and abs(int(row[2]) - player_duration) <= tol:
                return row
    return hits[0]


def mixed_search(original_search, song, artist, source, trans_only, provider_duration_ms,
                 prefer_precise, locked, started, player_track_id=None, require_pair=False):
    """Query every source, compare the answers, return the best one."""
    order = mixed_priority(source)
    player_duration = int(provider_duration_ms or 0)
    hits = []
    tried = []
    # Capture the payload flags now. Later probes overwrite this worker's
    # thread-local metadata even when the first candidate ultimately wins.
    def remember_hit(provider, lyric, duration):
        getter = getattr(_G.get('LyricSearchEngine'), 'last_provider_meta', None)
        try:
            meta = getter() if callable(getter) else {}
            flags = {k: v for k, v in meta.items() if k.startswith('lyric_payload_')}
        except Exception:
            flags = {}
        hits.append((provider, lyric, duration, flags))

    # Keep the first mismatch as fallback and stop on the first duration match.
    def matches(ms):
        return player_duration <= 0 or (ms > 0 and abs(ms - player_duration) <= max(3500, int(player_duration * 0.03)))

    for provider in order:
        if time.monotonic() - started > PROVIDER_CALL_BUDGET_SEC:
            tried.append('%s:budget' % provider)
            break
        lyric, duration, state = _mixed_try(
            original_search, song, artist, provider, trans_only, player_duration,
            prefer_precise, started, player_track_id, require_pair, source=source)
        if lyric:
            remember_hit(provider, lyric, duration)
            tried.append('%s:hit' % provider)
            if matches(duration):
                break
        else:
            tried.append('%s:%s' % (provider, state))
    if not hits and trans_only and not require_pair:
        # nothing translated anywhere: accept the ordinary lyric (a Chinese song's own
        # words are already what the viewer wants to read).
        for provider in order:
            if time.monotonic() - started > PROVIDER_CALL_BUDGET_SEC:
                tried.append('%s:budget-ordinary' % provider)
                break
            lyric, duration, state = _mixed_try(
                original_search, song, artist, provider, False, player_duration,
                prefer_precise, started, player_track_id, require_pair, source=source)
            if lyric:
                remember_hit(provider, lyric, duration)
                tried.append('%s:hit-ordinary' % provider)
                if matches(duration):
                    break
            else:
                tried.append('%s:%s-ordinary' % (provider, state))
    best = _mixed_pick(hits, player_duration)
    if best is None:
        log('混合词源比对无结果', detail='song=%s | artist=%s | order=%s | tried=%s' % (
            song, artist, ','.join(order), ','.join(tried) or 'none'))
        return None
    provider, lyric, duration, flags = best
    source_duration = duration
    if locked:
        duration = player_duration
    elif player_duration > 0 and (duration <= 0 or abs(duration - player_duration) > max(
            3500, int(player_duration * 0.03))):
        # Words travel, the player's transport stays authoritative.
        duration = player_duration
    try:
        engine = _G.get('LyricSearchEngine')
        if engine is not None:
            meta = {
                'lyric_payload_source': provider, **flags,
                'source': provider, 'duration_ms': int(source_duration or 0),
                'matched_song': song, 'matched_artist': artist,
                'identity_layer': EXT_TAG, 'identity_reason': 'mixed-source-priority',
            }
            if player_track_id and source == '网易云':
                # src137 checks the player's ID even when we borrowed the words.
                meta['netease_song_id'] = str(player_track_id).strip().split('_')[0]
                if provider != '网易云':
                    meta['borrowed_from'] = provider
            engine._set_provider_meta(**meta)
    except Exception as exc:
        log('混合词源元数据写入失败', exc=exc)
    detail = ('song=%s | artist=%s | chosen=%s | order=%s | rank=%d | candidates=%d | '
              'duration=%d | player_duration=%d | tried=%s') % (
        song, artist, provider, ','.join(order), order.index(provider) + 1, len(hits),
        int(duration or 0), player_duration, ','.join(tried) or 'none')
    log('混合词源比对完成', detail=detail)
    try:
        sink = _G.get('write_error_log')
        if callable(sink):
            sink('混合词源比对完成', detail=detail)
    except Exception:
        pass
    return lyric, int(duration or 0)


def mixed_priority_dialog(panel):
    """Priority picker built from three combos - nothing to drag, nothing to get stuck."""
    q = _qt()
    Widgets = q['QtWidgets']
    providers = list(_provider_order_default())
    cfg = mixed_cfg()
    order = list(cfg.get('priority') or providers)
    for provider in providers:
        if provider not in order:
            order.append(provider)
    order = order[:len(providers)]

    dlg = Widgets.QDialog(panel)
    dlg.setWindowTitle('混合词源 · 优先级')
    dlg.setMinimumWidth(420)
    lay = Widgets.QVBoxLayout(dlg)
    hint = Widgets.QLabel(
        '开启「混合词源」后，先只问第 1 优先的源；它没有歌词或超时，才按顺序问下一个。'
        '同一首歌里每个源只会被问一次。改好后点「保存」立即生效（会重新获取当前这首），'
        '「取消」不保存。')
    hint.setWordWrap(True)
    lay.addWidget(hint)

    enable = Widgets.QCheckBox('启用混合词源')
    enable.setChecked(bool(cfg.get('enabled')))
    lay.addWidget(enable)

    combos = []
    for rank in range(len(providers)):
        row = Widgets.QHBoxLayout()
        row.addWidget(Widgets.QLabel('第 %d 优先' % (rank + 1)))
        combo = Widgets.QComboBox()
        for provider in providers:
            combo.addItem(provider)
        if rank < len(order):
            idx = combo.findText(order[rank])
            combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.setMinimumWidth(160)
        row.addWidget(combo, 1)
        combos.append(combo)
        lay.addLayout(row)

    warn = Widgets.QLabel('')
    warn.setWordWrap(True)
    lay.addWidget(warn)

    def current_order():
        return [c.currentText() for c in combos]

    def check_dupes(*_a):
        picked = current_order()
        dupes = [p for p in set(picked) if picked.count(p) > 1]
        warn.setText('⚠ 有重复的源（%s），保存时会自动去重' % '、'.join(dupes) if dupes else '')
        return not dupes

    for combo in combos:
        combo.currentIndexChanged.connect(_safe_slot(check_dupes))

    buttons = Widgets.QHBoxLayout()
    save_btn = Widgets.QPushButton('保存')
    cancel_btn = Widgets.QPushButton('取消')
    buttons.addStretch()
    buttons.addWidget(cancel_btn)
    buttons.addWidget(save_btn)
    lay.addLayout(buttons)

    state = {'ok': False, 'changed': False}
    before = {'enabled': bool(cfg.get('enabled')),
              'priority': list(cfg.get('priority') or providers)}

    def persist():
        picked = []
        for provider in current_order():
            if provider not in picked:
                picked.append(provider)
        for provider in providers:
            if provider not in picked:
                picked.append(provider)
        try:
            data = load_ext_settings()
            target = dict(data.get('mixed_source') or {})
            target['enabled'] = bool(enable.isChecked())
            target['priority'] = picked
            data['mixed_source'] = target
            save_ext_settings(data)
            written = (load_ext_settings().get('mixed_source') or {}).get('priority') or []
        except Exception as exc:
            log('混合词源保存失败', exc=exc)
            warn.setText('⚠ 保存失败：%r' % (exc,))
            state['ok'] = False
            return False
        _write_mixed_priority(picked)
        after = mixed_cfg()
        state['ok'] = (list(written) == list(picked)
                       and list(after.get('priority') or []) == list(picked)
                       and bool(after.get('enabled')) == bool(target['enabled']))
        state['changed'] = (bool(after.get('enabled')) != before['enabled']
                            or list(after.get('priority') or []) != before['priority'])
        detail = 'enabled=%d | priority=%s | written=%s | effective=%s' % (
            1 if target['enabled'] else 0, ','.join(picked), ','.join(written),
            ','.join(after.get('priority') or []))
        log('混合词源已保存', detail=detail)
        if state['changed']:
            # Lyrics cached under the previous order must not answer the new order.
            _mixed_bust_cache('priority-dialog')
        warn.setText('已保存：%s' % ' > '.join(picked) if state['ok']
                     else '⚠ 写入后读回不一致，请再点一次「保存」')
        try:
            panel.status.setText('状态：混合词源 %s（%s）' % (
                '已开启' if target['enabled'] else '已关闭',
                ' > '.join(after.get('priority') or written)))
        except Exception:
            pass
        _refresh_mixed_check(panel)
        return state['ok']

    def do_save():
        if persist() and state['ok']:
            dlg.accept()

    save_btn.clicked.connect(_safe_slot(do_save))

    def _changed(*_a):
        check_dupes()

    enable.toggled.connect(_safe_slot(_changed))
    for combo in combos:
        combo.currentIndexChanged.connect(_safe_slot(_changed))
    cancel_btn.clicked.connect(dlg.reject)
    check_dupes()
    accepted = dlg.exec_()
    if accepted and state['ok'] and state['changed']:
        # A new order is a mode switch: re-fetch this track now, not on the next song.
        _mixed_apply_live(panel, 'priority')
    return accepted


def _refresh_mixed_check(panel):
    check = _MIXED.get('check')
    if check is None:
        return
    try:
        cfg = mixed_cfg()
        check.blockSignals(True)
        check.setChecked(bool(cfg.get('enabled')))
        check.blockSignals(False)
        check.setToolTip('混合词源：先问第 1 优先的源，没有歌词或超时才按顺序问下一个（当前：%s）' % (
            ' > '.join(cfg.get('priority') or [])))
    except Exception:
        pass


def _install_mixed_source_ui(panel):
    if _MIXED.get('check') is not None:
        return True
    combo = getattr(panel, 'source_combo', None)
    if combo is None:
        return False
    layout = _layout_containing(combo)
    if layout is None:
        return False
    q = _qt()
    Widgets = q['QtWidgets']
    check = Widgets.QCheckBox('混合词源')
    check.setObjectName('extMixedSourceCheck')
    check.setChecked(bool(mixed_cfg().get('enabled')))

    def _toggled(state):
        before = mixed_cfg()
        data = load_ext_settings()
        target = dict(data.get('mixed_source') or {})
        target['enabled'] = bool(state)
        # keep the effective (sidecar-aware) order; never fall back to the old default order
        target['priority'] = mixed_priority(combo.currentText())
        if not _save_ui_settings(panel, '混合词源', {'mixed_source': target}):
            _refresh_mixed_check(panel)
            return
        after = mixed_cfg()
        log('混合词源已切换', detail='enabled=%d | priority=%s | effective=%s' % (
            1 if state else 0, ','.join(target['priority']),
            ','.join(after.get('priority') or [])))
        try:
            panel.status.setText('状态：混合词源%s（%s）' % (
                '已开启' if state else '已关闭', ' > '.join(after.get('priority') or [])))
        except Exception:
            pass
        if before != after:
            _mixed_bust_cache('toggle')
            _mixed_apply_live(panel, 'toggle')
        _refresh_mixed_check(panel)

    check.toggled.connect(_safe_slot(_toggled))
    prio_btn = Widgets.QPushButton('优先…')
    prio_btn.setFixedWidth(64)
    prio_btn.setToolTip('设置混合词源的优先级')
    def _open_priority(_checked=False, p=panel):
        try:
            mixed_priority_dialog(p)
        except Exception as exc:
            log('混合词源优先级窗口失败', exc=exc)
            try:
                q2 = _qt()
                q2['QtWidgets'].QMessageBox.warning(p, '混合词源优先级', '打开失败：%r' % (exc,))
            except Exception:
                pass

    prio_btn.clicked.connect(_safe_slot(_open_priority))
    if not _insert_widgets_near(combo, [check, prio_btn]):
        log('插入混合词源控件失败', detail='anchor=source_combo | reason=no-layout')
        return False
    _MIXED['panel'] = _weak(panel)
    _MIXED['check'] = check
    _MIXED['btn'] = prio_btn
    _STATE['mixed_ui'] = True
    _refresh_mixed_check(panel)
    log('混合词源控件已安装', detail='anchor=source_combo | %s' % (
        ' > '.join(mixed_cfg().get('priority') or [])))
    return True


# --------------------------------------------------------------------------------------
# per-character font size: random inside a range, several patterns
# --------------------------------------------------------------------------------------
CHAR_SIZE_MODES = (
    ('uniform', '均匀随机'),
    ('center', '中间大、两端小'),
    ('edges', '两端大、中间小'),
    ('alternate', '大小交替'),
    ('wave', '波浪起伏'),
    ('word_first', '词首/每两三字加重'),
)
CHAR_SIZE_MIN_PT = 6
CHAR_SIZE_MAX_PT = 300
_CHAR_SCALE_CACHE = {}
_CHAR_SIZE_CFG = {'stamp': None, 'value': None}


def _default_char_size_cfg():
    return {'enabled': False, 'scope': 'relative', 'delta_pct': 25, 'min_pt': 22, 'max_pt': 40,
            'mode': 'uniform', 'avoid_adjacent_equal': True}


def char_size_cfg():
    stamp = _settings_generation()
    if _CHAR_SIZE_CFG['value'] is not None and _CHAR_SIZE_CFG['stamp'] == stamp:
        return _CHAR_SIZE_CFG['value']
    try:
        cfg = dict(load_ext_settings().get('char_size') or _default_char_size_cfg())
    except Exception:
        cfg = _default_char_size_cfg()
    _CHAR_SIZE_CFG['stamp'] = stamp
    _CHAR_SIZE_CFG['value'] = cfg
    return cfg


def char_size_seed(identity, line_index, text, cfg):
    import zlib
    key = '%s|%s|%s|%s|%s|%s' % (
        _clean(identity), int(line_index), str(text or ''),
        _as_int(cfg.get('min_pt'), 22), _as_int(cfg.get('max_pt'), 40),
        str(cfg.get('mode') or 'uniform'))
    return int(zlib.crc32(key.encode('utf-8')) & 0xFFFFFFFF)


def pick_char_sizes(text, min_pt, max_pt, mode, seed, avoid_equal=True):
    """Return one target point size per character."""
    text = str(text or '')
    n = len(text)
    if n <= 0:
        return []
    lo = max(CHAR_SIZE_MIN_PT, min(CHAR_SIZE_MAX_PT, int(min_pt)))
    hi = max(lo, min(CHAR_SIZE_MAX_PT, int(max_pt)))
    rng = random.Random(int(seed))
    mode = str(mode or 'uniform')
    mid = (lo + hi) / 2.0
    band = (hi - lo) / 2.0
    sizes = []
    if mode == 'wave':
        period = rng.choice((5, 6, 7, 8, 9))
        phase = rng.uniform(0, 2 * math.pi)
        for i in range(n):
            frac = 0.5 + 0.5 * math.sin(2 * math.pi * i / float(period) + phase)
            sizes.append(int(round(lo + (hi - lo) * frac)))
    elif mode == 'alternate':
        big = rng.randint(int(round(mid)), hi)
        small = rng.randint(lo, max(lo, int(round(mid))))
        start_big = rng.random() < 0.5
        for i in range(n):
            sizes.append(big if ((i % 2 == 0) == start_big) else small)
    elif mode == 'word_first':
        for i, ch in enumerate(text):
            heavy = (i == 0) or (text[i - 1] in ' \u3000,.;:!?/|~-') or (i % 3 == 0)
            if heavy:
                sizes.append(rng.randint(int(round(mid + band * 0.35)), hi))
            else:
                sizes.append(rng.randint(lo, max(lo, int(round(mid - band * 0.15)))))
    elif mode == 'center':
        for i in range(n):
            weight = 1.0 - (abs((i + 0.5) / n - 0.5) * 2.0) * 0.55
            target = lo + (hi - lo) * max(0.15, weight)
            jitter = rng.uniform(-band * 0.18, band * 0.18)
            sizes.append(int(round(max(lo, min(hi, target + jitter)))))
    elif mode == 'edges':
        for i in range(n):
            weight = (abs((i + 0.5) / n - 0.5) * 2.0) * 0.85 + 0.1
            target = lo + (hi - lo) * min(1.0, weight)
            jitter = rng.uniform(-band * 0.18, band * 0.18)
            sizes.append(int(round(max(lo, min(hi, target + jitter)))))
    else:
        for _ in range(n):
            sizes.append(rng.randint(lo, hi))
    if avoid_equal and n > 1:
        for i in range(1, n):
            if sizes[i] == sizes[i - 1]:
                delta = max(1, int(round(band * 0.25)))
                if sizes[i] + delta <= hi:
                    sizes[i] += delta
                elif sizes[i] - delta >= lo:
                    sizes[i] -= delta
    # spaces/single-column chars should not be enlarged on their own
    for i, ch in enumerate(text):
        if ch.strip() == '':
            sizes[i] = lo
    return sizes


def char_scales_for_window(window, cfg):
    """Per-character scale factors (>=1.0) that realise the random sizes."""
    text = str(getattr(window, 'full_text', '') or '')
    if not text:
        return []
    try:
        line_index = int(getattr(window, 'displayed_line_index', -1))
    except Exception:
        line_index = -1
    identity = str(_LINE_SIZE_TRACK.get('identity') or '')
    line_pt = _typography_line_pt(window) if cfg.get('scope') != 'absolute' else 0
    lo, hi = _typography_char_range(cfg, line_pt)
    seed = char_size_seed(identity, line_index, text, cfg)
    seed += _TYPOGRAPHY_REROLLS.get(_clean(identity), 0)
    key = (seed, lo, hi, str(cfg.get('mode') or 'uniform'), bool(cfg.get('avoid_adjacent_equal', True)), text)
    sizes = _CHAR_SCALE_CACHE.get(key)
    if sizes is None:
        sizes = pick_char_sizes(text, lo, hi, cfg.get('mode'), seed,
                                bool(cfg.get('avoid_adjacent_equal', True)))
        _CHAR_SCALE_CACHE[key] = sizes
        if len(_CHAR_SCALE_CACHE) > 512:
            for old_key in list(_CHAR_SCALE_CACHE.keys())[:128]:
                _CHAR_SCALE_CACHE.pop(old_key, None)
    base = float(max(1, lo))
    limit = 4.0 if 'AUDIO_EMPHASIS_ABSOLUTE_MAX_SCALE' not in _G else float(
        _G.get('AUDIO_EMPHASIS_ABSOLUTE_MAX_SCALE') or 4.0)
    return [max(1.0, min(limit, float(s) / base)) for s in sizes]


def inject_char_scales(window):
    cfg = char_size_cfg()
    if not cfg.get('enabled'):
        return False
    try:
        scales = char_scales_for_window(window, cfg)
        if not scales:
            return False
        window._audio_emphasis_latched_scales = list(scales)
        window._audio_emphasis_target_scales = list(scales)
        return True
    except Exception as exc:
        log('每字字号注入失败', exc=exc)
        return False


def _make_char_reset(original):
    def _ext(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        try:
            inject_char_scales(self)
        except Exception:
            pass
        try:
            _log_sync_offset(self)
        except Exception:
            pass
        return result
    return _ext


def _make_char_tick(original):
    def _ext(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        try:
            inject_char_scales(self)
        except Exception:
            pass
        return result
    return _ext


def _make_char_snapshot(original):
    def _ext(self, length=None, *args, **kwargs):
        lane = original(self, length, *args, **kwargs)
        try:
            cfg = char_size_cfg()
            if cfg.get('enabled'):
                ours = char_scales_for_window(self, cfg)
                if ours:
                    n = min(len(ours), len(lane) if lane else len(ours))
                    merged = []
                    for i in range(n):
                        a = float(lane[i]) if lane and i < len(lane) else 1.0
                        merged.append(max(a, float(ours[i])))
                    return merged
        except Exception:
            pass
        return lane
    return _ext


def _patch_char_size(panel_cls):
    window_cls = _G.get('LyricWindow')
    if not callable(window_cls):
        log('每字字号未安装', detail='LyricWindow missing')
        return False
    targets = (('check_lyric_time', _make_char_reset),
               ('_tick_audio_emphasis', _make_char_tick),
               ('_audio_emphasis_snapshot_scales', _make_char_snapshot))
    patched = 0
    for name, factory in targets:
        original = getattr(window_cls, name, None)
        if not callable(original):
            log('每字字号跳过', detail='LyricWindow.%s missing' % name)
            continue
        setattr(window_cls, name, factory(original))
        patched += 1
    _STATE['char_size_patch'] = patched > 0
    log('每字字号已安装', detail='hooks=%d | sizes=%s | settings=%s' % (
        patched, char_size_summary(), ext_settings_path()))
    return patched > 0


def char_size_summary():
    cfg = char_size_cfg()
    if not cfg.get('enabled'):
        return '关闭'
    if cfg.get('scope') == 'absolute':
        lo, hi = _typography_char_range(cfg, 0)
        span = f'绝对范围 · {lo}–{hi} pt'
    else:
        span = f'跟随行字号 · {cfg["delta_pct"]}%'
    return span + ' · ' + dict(CHAR_SIZE_MODES).get(cfg.get('mode'), '均匀随机')


def char_size_dialog(panel):
    return typography_hierarchy_dialog(panel, 1)


def _open_char_size(panel):
    try:
        char_size_dialog(panel)
    except Exception as exc:
        log('每字字号窗口失败', exc=exc)
        try:
            q = _qt()
            q['QtWidgets'].QMessageBox.warning(panel, '每字字号随机', '打开失败：%r' % (exc,))
        except Exception:
            pass


# --------------------------------------------------------------------------------------
# 高潮起伏加大 + 颤抖: renderer hooks (1.17.0)
# --------------------------------------------------------------------------------------
_CLIMAX_FX_TOOLTIP = (
    '实时监听当前播放器音频起伏，副歌/高潮爆发时自动加大歌词字号并增强情绪颤抖；'
    '支持 SPlayer-Next 及网易云/QQ/酷狗。')


def _climax_fx_process_key(value):
    """Process names compare like the host monitor: basename + lower-case."""
    text = str(value or '').strip()
    if not text:
        return ''
    try:
        text = os.path.basename(text)
    except Exception:
        pass
    return str(text or '').strip().lower()


def _climax_fx_splayer_active():
    """True only while SPlayer-Next direct mode is online and owns the clock."""
    try:
        info = splayer_direct_status()
        if not isinstance(info, dict) or not info.get('online'):
            return False
        if info.get('enabled') is False:
            return False
        return bool(info.get('active')) or str(info.get('state') or '').lower() == 'playing'
    except Exception:
        return False


def _make_climax_target_process(original):
    """Wrap ``ControlPanel._audio_emphasis_target_process`` for SPlayer-Next."""
    @functools.wraps(original)
    def _ext(self, *args, **kwargs):
        try:
            if _climax_fx_splayer_active():
                return CLIMAX_FX_TARGET_PROCESS
        except Exception:
            pass
        return original(self, *args, **kwargs)

    try:
        _ext._h96_climax_target = True
        _ext._h96_climax = True
        _ext._limbus_layer = EXT_TAG
    except Exception:
        pass
    return _ext


def _climax_fx_target_for_window(window):
    """Resolve the player process the keep-alive should monitor."""
    if _climax_fx_splayer_active():
        return CLIMAX_FX_TARGET_PROCESS
    panel = _deref(_CLIMAX_FX_UI.get('panel'))
    if panel is not None:
        resolver = getattr(panel, '_audio_emphasis_target_process', None)
        if callable(resolver):
            try:
                target = str(resolver() or '').strip()
                if target:
                    return target
            except Exception:
                pass
    try:
        monitor = getattr(window, 'audio_emphasis_monitor', None)
        snap = monitor.snapshot() if monitor is not None else {}
        return str((snap or {}).get('target') or '')
    except Exception:
        return ''


def _climax_fx_configure_monitor(monitor, target):
    """Configure the host monitor; supports both the new and the legacy API."""
    configure = getattr(monitor, 'configure', None)
    if callable(configure):
        configure(enabled=True, process_name=target)
        return True
    target_fn = getattr(monitor, 'set_target_process', None)
    enabled_fn = getattr(monitor, 'set_enabled', None)
    if callable(target_fn):
        target_fn(target)
    if callable(enabled_fn):
        enabled_fn(True)
    return callable(target_fn) or callable(enabled_fn)


def _climax_fx_keepalive(window, now_mono=None):
    """At most once per 2 s, make sure the audio monitor stays enabled/bound."""
    try:
        if not climax_fx_enabled():
            return False
        monitor = getattr(window, 'audio_emphasis_monitor', None)
        if monitor is None:
            return False
        now = time.monotonic() if now_mono is None else _climax_float(now_mono, 0.0)
        last = _climax_float(getattr(window, '_ext_climax_audio_check_at', -1e9), -1e9)
        if now - last < 2.0:
            return False
        window._ext_climax_audio_check_at = now
        try:
            snap = monitor.snapshot()
        except Exception:
            snap = {}
        if not isinstance(snap, dict):
            snap = {}
        enabled = bool(snap.get('enabled'))
        current = _climax_fx_process_key(snap.get('target'))
        target = _climax_fx_target_for_window(window)
        if enabled and (not target or _climax_fx_process_key(target) == current):
            return False
        return bool(_climax_fx_configure_monitor(monitor, target))
    except Exception:
        return False


def _climax_fx_tracker(window):
    tracker = getattr(window, '_ext_climax_tracker', None)
    if not isinstance(tracker, ClimaxEnergyTracker):
        tracker = ClimaxEnergyTracker()
        try:
            window._ext_climax_tracker = tracker
        except Exception:
            pass
    return tracker


def _make_climax_shake(original):
    """Temporarily add energy-driven shake, then restore the user's sliders."""
    @functools.wraps(original)
    def _ext(self, *args, **kwargs):
        if not climax_fx_enabled():
            return original(self, *args, **kwargs)
        try:
            _climax_fx_keepalive(self)
        except Exception:
            pass

        energy = 0.0
        preset_key = 'standard'
        try:
            cfg = climax_fx_cfg()
            preset_key = _climax_fx_preset_key(cfg.get('preset'))
            text = str(getattr(self, 'full_text', '') or '')
            char_index = _climax_float(getattr(self, 'char_index', 0), 0.0)
            monitor = getattr(self, 'audio_emphasis_monitor', None)
            if text and char_index > 0.0 and monitor is not None:
                tracker = _climax_fx_tracker(self)
                try:
                    snap = monitor.snapshot()
                except Exception:
                    snap = {}
                if isinstance(snap, dict) and snap.get('available') is False:
                    tracker.reset()
                    energy = 0.0
                else:
                    energy = tracker.update(snap, preset=preset_key)
                self._ext_climax_energy = float(energy)
            else:
                self._ext_climax_energy = 0.0
        except Exception:
            energy = 0.0

        if energy > 0.02:
            params = None
            try:
                params = _climax_fx_preset_params(preset_key)
            except Exception:
                params = None
            if params is not None:
                base_amp = getattr(self, 'shake_intensity', 0.0)
                base_spd = getattr(self, 'shake_speed', 0.0)
                try:
                    self.shake_intensity = min(
                        14.0, _climax_float(base_amp, 0.0)
                        + energy * _climax_float(params.get('shake_amp'), 0.0))
                    self.shake_speed = min(
                        6.0, _climax_float(base_spd, 0.0)
                        + energy * _climax_float(params.get('shake_speed'), 0.0))
                    return original(self, *args, **kwargs)
                finally:
                    # Never leak the temporary climax values into the user's sliders.
                    self.shake_intensity = base_amp
                    self.shake_speed = base_spd
        return original(self, *args, **kwargs)

    try:
        _ext._h96_climax = True
        _ext._limbus_layer = EXT_TAG
    except Exception:
        pass
    return _ext


def _make_climax_scales(original):
    """Boost every glyph scale while a climax is active."""
    @functools.wraps(original)
    def _ext(self, length=None, *args, **kwargs):
        scales = original(self, length, *args, **kwargs)
        try:
            if not climax_fx_enabled():
                return scales
            if not str(getattr(self, 'full_text', '') or ''):
                return scales
            energy = _climax_float(getattr(self, '_ext_climax_energy', 0.0), 0.0)
            if energy <= 0.02:
                return scales
            preset_key = _climax_fx_preset_key(climax_fx_cfg().get('preset'))
            params = _climax_fx_preset_params(preset_key)
            boost = 1.0 + energy * _climax_float(params.get('scale_boost'), 0.0)
            source = list(scales) if scales is not None else []
            if not source:
                return scales
            out = []
            for value in source:
                number = _climax_float(value, 0.0)
                if number <= 0.0:
                    out.append(value)
                    continue
                out.append(min(1.65, max(number, boost)))
            return out
        except Exception:
            return scales

    try:
        _ext._h96_climax = True
        _ext._limbus_layer = EXT_TAG
    except Exception:
        pass
    return _ext


def _patch_climax_fx(module_globals):
    """Install the 高潮加大颤抖 audio-process, shake and scale hooks."""
    g = module_globals or {}
    patched = 0
    panel_cls = g.get('ControlPanel')
    if panel_cls is not None:
        original_target = getattr(panel_cls, '_audio_emphasis_target_process', None)
        if callable(original_target):
            if getattr(original_target, '_h96_climax_target', False):
                patched += 1
            else:
                try:
                    panel_cls._audio_emphasis_target_process = \
                        _make_climax_target_process(original_target)
                    patched += 1
                except Exception as exc:
                    log('高潮加大颤抖音频进程包装失败', exc=exc)
        else:
            log('高潮加大颤抖跳过音频进程', detail='ControlPanel._audio_emphasis_target_process missing')

    window_cls = g.get('LyricWindow')
    if callable(window_cls):
        for name, factory in (('update_shake', _make_climax_shake),
                              ('_audio_emphasis_snapshot_scales', _make_climax_scales)):
            original = getattr(window_cls, name, None)
            if not callable(original):
                log('高潮加大颤抖跳过钩子', detail='LyricWindow.%s missing' % name)
                continue
            if getattr(original, '_h96_climax', False):
                patched += 1
                continue
            try:
                setattr(window_cls, name, factory(original))
                patched += 1
            except Exception as exc:
                log('高潮加大颤抖钩子安装失败', detail='hook=%s' % name, exc=exc)
    else:
        log('高潮加大颤抖跳过渲染钩子', detail='LyricWindow missing')

    _STATE['climax_patch'] = bool(patched)
    if patched:
        log('高潮加大颤抖已安装', detail=(
            'hooks=%d | target=SPlayer-Next-aware | shake=restore-in-finally | '
            'scales=boost-per-line') % patched)
    return bool(patched)


def _climax_fx_status_text(cfg=None):
    cfg = cfg if isinstance(cfg, dict) else climax_fx_cfg()
    key = _climax_fx_preset_key(cfg.get('preset'))
    return '高潮加大颤抖%s（%s）' % (
        '已开启' if bool(cfg.get('enabled', True)) else '已关闭',
        CLIMAX_FX_PRESET_LABELS.get(key, key))


def _climax_fx_persist_ui(enabled, preset):
    try:
        save_ext_settings({'climax_fx': {
            'enabled': bool(enabled),
            'preset': _climax_fx_preset_key(preset)}})
        return True
    except Exception as exc:
        log('高潮加大颤抖设置保存失败', exc=exc)
        return False


def _climax_fx_show_status(panel):
    try:
        panel.status.setText('状态：%s' % _climax_fx_status_text())
    except Exception:
        pass


def _install_climax_fx_ui(panel):
    """Insert the 高潮加大颤抖 checkbox + preset combo into the 动态 card."""
    if panel is None:
        return False
    try:
        if getattr(panel, '_ext_climax_fx_check', None) is not None:
            return True
    except Exception:
        pass
    anchor = None
    anchor_name = ''
    for name in ('shake_intensity_label', 'shake_intensity_slider',
                 'audio_emphasis_check'):
        candidate = getattr(panel, name, None)
        if candidate is not None:
            anchor = candidate
            anchor_name = name
            break
    if anchor is None:
        log('高潮加大颤抖开关未安装', detail='anchor=shake/audio-emphasis missing')
        return False

    try:
        q = _qt()
        Widgets = q['QtWidgets']
        if Widgets.QApplication.instance() is None:
            return False
        cfg = climax_fx_cfg()
        check = Widgets.QCheckBox('高潮加大颤抖')
        check.setObjectName('extClimaxFxCheck')
        check.setChecked(bool(cfg.get('enabled', True)))
        check.setToolTip(_CLIMAX_FX_TOOLTIP)
        combo = Widgets.QComboBox()
        combo.setObjectName('extClimaxPresetCombo')
        combo.setToolTip('选择高潮加强幅度：柔和 / 标准 / 激昂')
        for key in CLIMAX_FX_PRESET_ORDER:
            combo.addItem(CLIMAX_FX_PRESET_LABELS[key], key)
        combo.setCurrentIndex(max(0, combo.findData(_climax_fx_preset_key(cfg.get('preset')))))
    except Exception as exc:
        log('创建高潮加大颤抖控件失败', exc=exc)
        return False

    def _toggled(state):
        enabled = bool(state)
        if not _climax_fx_persist_ui(enabled, combo.currentData()):
            panel.status.setText('状态：高潮设置未保存，请检查 ext_settings.json。')
            return
        _climax_fx_show_status(panel)
        log('高潮加大颤抖已切换', detail='enabled=%d | preset=%s' % (
            1 if enabled else 0, _climax_fx_preset_key(combo.currentData())))

    def _preset_changed(_index):
        preset = _climax_fx_preset_key(combo.currentData())
        if not _climax_fx_persist_ui(bool(check.isChecked()), preset):
            panel.status.setText('状态：高潮设置未保存，请检查 ext_settings.json。')
            return
        _climax_fx_show_status(panel)
        log('高潮加大颤抖预设已切换', detail='preset=%s | enabled=%d' % (
            preset, 1 if check.isChecked() else 0))

    try:
        check.toggled.connect(_safe_slot(_toggled))
        combo.currentIndexChanged.connect(_safe_slot(_preset_changed))
    except Exception as exc:
        log('绑定高潮加大颤抖控件失败', exc=exc)
        return False
    if not _insert_after(anchor, [check, combo]):
        log('插入高潮加大颤抖控件失败', detail='anchor=%s | reason=no-layout' % anchor_name)
        return False
    try:
        panel._ext_climax_fx_check = check
        panel._ext_climax_fx_combo = combo
    except Exception:
        pass
    _CLIMAX_FX_UI['panel'] = _weak(panel)
    _STATE['climax_ui'] = True
    log('高潮加大颤抖控件已安装', detail='anchor=%s | %s' % (
        anchor_name, _climax_fx_status_text()))
    return True


def _is_chinese_value(text):
    """True when the string is made of Han characters (allowing short latin tails)."""
    value = str(text or '').strip()
    if not value:
        return False
    han = sum(1 for ch in value if '\u4e00' <= ch <= '\u9fff')
    latin = sum(1 for ch in value if ch.isascii() and ch.isalpha())
    return han >= 2 and han >= latin


def _chinese_identity(song, artist):
    return _is_chinese_value(song) and (_is_chinese_value(artist) or not str(artist or '').strip())


# --------------------------------------------------------------------------------------
# sync offset diagnostic (read-only, sampled)
# --------------------------------------------------------------------------------------
_SYNC_DIAG = {'mono': 0.0, 'enabled': True}


def _log_sync_offset(window):
    """Log position-vs-line-start at each line change so a constant offset is visible."""
    try:
        now = time.monotonic()
        pos = getattr(window, '_last_position_ms', None)
        idx = int(getattr(window, 'displayed_line_index', -1) or -1)
        timeline = getattr(window, 'lyric_timeline', None) or []
        if pos is None or not timeline or idx < 0 or idx >= len(timeline):
            return
        start = float(timeline[idx][0])
        nxt = float(timeline[idx + 1][0]) if idx + 1 < len(timeline) else 0.0
        changed = getattr(window, '_ext_sync_diag_idx', None) != idx
        stale = now - float(_SYNC_DIAG.get('mono', 0.0) or 0.0) >= 15.0
        if not changed and not stale:
            return
        if pos <= 0.0:
            return
        _SYNC_DIAG['mono'] = now
        window._ext_sync_diag_idx = idx
        delta = int(round(float(pos) - start))
        log('对齐诊断', detail='pos=%d | line=%d | start=%d | next=%d | delta=%+dms | dur=%d' % (
            int(pos), idx, int(start), int(nxt), delta,
            int(getattr(window, '_lyric_duration_ms', 0) or 0)))
    except Exception:
        pass



# --------------------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------------------
def _splayer_direct_cover_info(song, artist=''):
    """Only use the live bridge, never wake a player for a cover request."""
    def norm(value):
        return ' '.join(unicodedata.normalize('NFKC', str(value or '')).casefold().split())

    try:
        if not _splayer_enabled_fast():
            return None
        with _SPLAYER['lock']:
            bridge = _SPLAYER.get('bridge')
        if bridge is None or not bridge.is_online():
            return None
        snap = bridge.get_clock_snapshot()
        if not snap or not norm(song) or norm(song) != norm(snap.get('title')):
            return None
        if norm(artist) and norm(artist) != norm(snap.get('artist')):
            return None
        return {key: str(snap.get(key) or '').strip()
                for key in ('cover_url', 'album', 'track_id', 'track_source')}
    except Exception:
        return None


_SPLAYER_COVER_FAKE_IP = (_splayer_relay_ip.ip_network('198.18.0.0/15'),
                          _splayer_relay_ip.ip_network('2001:2::/48'))


def _splayer_cover_target(url):
    """Validate each hop without replacing the hostname needed by proxies and TLS."""
    import ipaddress
    import socket
    from urllib.parse import urlsplit

    if not url or len(url) > 4096 or re.search(r'[\x00-\x20\x7f\\]', url):
        return None
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if (parts.scheme not in ('http', 'https') or not host or parts.username is not None
            or port == 0 or '%' in host or not host.isascii()):
        return None
    if host == '127.0.0.1':
        with _SPLAYER['lock']:
            bridge = _SPLAYER.get('bridge')
        player_port = getattr(bridge, '_port', None)
        if not player_port:
            player_port = urlsplit(getattr(bridge, '_base_url', '')).port
        return (parts, host) if port and port == player_port else None

    # Fake-IP exceptions apply to DNS answers only, never to literal addresses.
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        if not _splayer_relay_public_hostname(host):
            return None
    else:
        if any(literal in net for net in _SPLAYER_COVER_FAKE_IP):
            return None
        return (parts, host) if _splayer_relay_public_ip(literal) else None

    try:
        rows = socket.getaddrinfo(host, port or (443 if parts.scheme == 'https' else 80),
                                  type=socket.SOCK_STREAM)
    except OSError:
        rows = []
    if not rows:
        # Permit remote DNS only when requests will actually use a proxy for this URL.
        from requests.utils import get_environ_proxies, select_proxy
        if not select_proxy(url, get_environ_proxies(url)):
            return None
    for row in rows:
        ip = ipaddress.ip_address(row[4][0])
        if not _splayer_relay_public_ip(ip) and not any(ip in net for net in _SPLAYER_COVER_FAKE_IP):
            return None
    return parts, host


def _splayer_fetch_direct_cover(http, song, artist, headers, out_path, *, info=None, save_art=None):
    """Fetch in the existing art worker. All failures fall through to host search."""
    from urllib.parse import urljoin

    limit = 8 * 1024 * 1024
    info = info or _splayer_direct_cover_info(song, artist)
    if not info:
        return '', ''
    track_id = str(info.get('track_id') or '')

    def finish(reason, path=''):
        log('SPlayer直连封面', detail=f'splayer-direct | id={track_id if track_id.isdecimal() else "-"} | {reason}')
        return (path, 'splayer-direct:' + track_id) if path else ('', '')

    try:
        url = info['cover_url']
        if not url:
            return finish('无封面地址')
        for hop in range(3):
            if not _splayer_cover_target(url):
                return finish(f'目标未通过校验或解析失败 | hop={hop}')
            response = http.get(url, headers=headers, timeout=4, stream=True, allow_redirects=False)
            try:
                status = response.status_code
                if status in (301, 302, 303, 307, 308):
                    location = response.headers.get('Location')
                    if hop == 2 or not location:
                        return finish(f'重定向超限或缺少地址 | HTTP {status}')
                    url = urljoin(url, location)
                    continue
                if status != 200:
                    return finish(f'HTTP {status}')
                if int(response.headers.get('Content-Length') or 0) > limit:
                    return finish('声明大小超过 8 MiB')
                data = bytearray()
                for chunk in response.iter_content(chunk_size=64 * 1024):
                    if chunk:
                        if len(data) + len(chunk) > limit:
                            return finish('读取大小超过 8 MiB')
                        data.extend(chunk)
                break
            finally:
                if callable(getattr(response, 'close', None)):
                    response.close()
        if not data:
            return finish('空响应')
        if _splayer_direct_cover_info(song, artist) != info:
            return finish('曲目已变更')
        save = save_art or _G.get('_h88_save_art_bytes')
        path = save(bytes(data), out_path)
        if not path:
            return finish('图片保存失败')
        return finish(f'命中 | bytes={len(data)} | redirects={hop}', path)
    except Exception as exc:
        return finish('请求失败 | ' + type(exc).__name__)


def _patch_splayer_cover_art(module_globals):
    g = module_globals

    def fetch(http, song, artist, headers, out_path, album):
        info = _splayer_direct_cover_info(song, artist)
        if not info:
            return ('', ''), {}
        # A worker for another edition must not populate its cache with this one.
        if album and info['album'] and str(album).strip().casefold() != info['album'].casefold():
            return ('', ''), {}
        result = _splayer_fetch_direct_cover(http, song, artist, headers, out_path,
                                             info=info, save_art=g.get('_h88_save_art_bytes'))
        return result, info

    qq = g.get('_h95f10f4_fetch_qq_art')
    if callable(qq) and not getattr(qq, '_ext_splayer_cover', False):
        @functools.wraps(qq)
        def fetch_qq(http, song, artist, duration_ms, headers, out_path, album=''):
            result, info = fetch(http, song, artist, headers, out_path, album)
            if result[0]:
                return result
            return qq(http, song, artist, duration_ms, headers, out_path, album or info.get('album', ''))

        fetch_qq._ext_splayer_cover = True
        g['_h95f10f4_fetch_qq_art'] = fetch_qq

    netease = g.get('_h95f10f4_fetch_netease_art')
    if callable(netease) and not getattr(netease, '_ext_splayer_cover', False):
        @functools.wraps(netease)
        def fetch_netease(http, song, artist, duration_ms, headers, preferred_id, out_path, album=''):
            result, info = fetch(http, song, artist, headers, out_path, album)
            if result[0]:
                return result
            if (not preferred_id and info.get('track_source', '').casefold() == 'netease'
                    and re.fullmatch(r'[0-9]+', info['track_id'])):
                preferred_id = info['track_id']
            return netease(http, song, artist, duration_ms, headers, preferred_id, out_path,
                           album or info.get('album', ''))

        fetch_netease._ext_splayer_cover = True
        g['_h95f10f4_fetch_netease_art'] = fetch_netease

    request = g.get('_h95f10f4_request_art')
    remember = g.get('_h95f10f4_remember_release_hint')
    if callable(request) and callable(remember) and not getattr(request, '_ext_splayer_cover', False):
        @functools.wraps(request)
        def request_art(panel, song, artist='', expected_duration_ms=0):
            info = _splayer_direct_cover_info(song, artist)
            if info and info['album']:
                try:
                    key = panel._track_identity(str(song).strip(), str(artist or '').strip())
                    if key:
                        remember(key, info['album'])
                except Exception:
                    pass
            return request(panel, song, artist, expected_duration_ms)

        request_art._ext_splayer_cover = True
        for name in ('_h95f10f4_request_art', '_h91_request_art', '_h87_request_art'):
            if g.get(name) is request:
                g[name] = request_art


def _restore_network_routing():
    """Exactly what the replaced entry point used to do (R9.2 routing)."""
    try:
        if callable(_G.get('_R92_QQ_SEARCH_PRE')):
            _G['_r2_qq_search_request'] = _G.get('_r9_2_qq_search_request')
        if callable(_G.get('_R92_NETEASE_ART_PRE')):
            _G['_h95f10f4_fetch_netease_art'] = _G.get('_r9_2_fetch_netease_art')
        _STATE['route_restored'] = True
    except Exception as exc:
        log('R9.2路由恢复失败', exc=exc)
    try:
        sink = _G.get('write_error_log')
        if callable(sink):
            sink('R9.2网络元数据路由激活', detail=(
                'qq-search=musicu-desktop-primary+legacy-standby | '
                'cover=trusted-netease-id-direct+release-search-fallback | '
                'identity/duration/clock/seek/render=unchanged | ext=%s' % EXT_TAG))
    except Exception:
        pass
    return True


# limbus-min-line-stay-typography-v1
_MIN_LINE_STAY_CACHE = {'generation': None, 'value': None}


def _min_line_stay_options(raw):
    raw = raw if isinstance(raw, dict) else {}
    return {'enabled': raw.get('enabled', True) if isinstance(raw.get('enabled', True), bool) else True,
            'min_ms': max(0, min(5000, _as_int(raw.get('min_ms'), 1200))),
            'max_extra_hold': max(1, min(6, _as_int(raw.get('max_extra_hold'), 3)))}


def min_line_stay_cfg():
    generation = _settings_generation()
    if _MIN_LINE_STAY_CACHE['generation'] != generation or _MIN_LINE_STAY_CACHE['value'] is None:
        value = load_ext_settings(peek=True)['min_line_stay']
        _MIN_LINE_STAY_CACHE.update(generation=_settings_generation(), value=value)
    return dict(_MIN_LINE_STAY_CACHE['value'])


def save_min_line_stay_cfg(**changes):
    value = _min_line_stay_options({**min_line_stay_cfg(), **changes})
    save_ext_settings({'min_line_stay': value})
    _MIN_LINE_STAY_CACHE.update(generation=_settings_generation(), value=value)
    return dict(value)


def _min_stay_now():
    return time.monotonic() * 1000.0


def _min_stay_stamp(window, now):
    window._ext_line_birth_mono = now
    window._ext_line_birth_index = getattr(window, 'displayed_line_index', -1)


def _min_stay_cap(window, cfg):
    return max(0, int(getattr(window, 'max_visible_subtitles', 1) or 1) - 1) + cfg['max_extra_hold']


def _min_stay_pending(row, now, cfg):
    birth = getattr(row, '_ext_min_stay_birth_mono', None)
    if (not cfg['enabled'] or not cfg['min_ms'] or birth is None
            or getattr(row, '_seek_interrupted', False) or getattr(row, '_ext_min_stay_released', False)):
        return False
    row._ext_min_stay_until_mono = birth + cfg['min_ms']
    return now < row._ext_min_stay_until_mono


def _min_stay_fade(window, rows):
    if not rows:
        return
    ids = {id(row) for row in rows}
    window.history_lines[:] = [row for row in window.history_lines if id(row) not in ids]
    fading = {id(row) for row in window.fading_lines}
    for row in rows:
        was_held = getattr(row, '_ext_min_stay_held', False)
        row._ext_min_stay_held = False
        row._ext_min_stay_until_mono = 0.0
        row._ext_min_stay_released = True
        if id(row) not in fading:
            if was_held and hasattr(row, '_h62_decay_hold_mono'):
                row._h62_decay_hold_mono = _min_stay_now()
                row._h62_decay_release_mono = 0.0
                row._h62_decay_progress = 0.0
                row._h62_decay_expired = False
                row._h65_capacity_progress = 0.0
                row._h69_optical_progress_floor = 0.0
            try:
                row.begin_fade()
            except Exception:
                pass
            window.fading_lines.append(row)
    try:
        ensure = getattr(window, '_ensure_fade_timer', None)
        if callable(ensure):
            ensure()
        else:
            fade_timer = getattr(window, 'fade_timer', None)
            if fade_timer is not None and not fade_timer.isActive():
                interval = getattr(window, '_animation_frame_interval', None)
                try:
                    delay = int((interval() if callable(interval) else interval) or 16)
                except Exception:
                    delay = 16
                fade_timer.start(delay if delay > 0 else 16)
    except Exception:
        pass
    window.update()


def _min_stay_disarm(window):
    timer = getattr(window, '_ext_min_stay_timer', None)
    if timer is not None:
        timer.stop()
    window._ext_min_stay_deadline = None


def _release_expired_min_stay(window, now_mono=None, force=False):
    now = _min_stay_now() if now_mono is None else now_mono
    cfg = min_line_stay_cfg()
    history = list(getattr(window, 'history_lines', ()) or ())
    held = [row for row in history if getattr(row, '_ext_min_stay_held', False)]
    if not held and (force or not cfg['enabled'] or not cfg['min_ms'] or len(history) <= _min_stay_cap(window, cfg)):
        _min_stay_disarm(window)
        return
    release_ids = {id(row) for row in held if force or not _min_stay_pending(row, now, cfg)}
    if not force:
        remaining = [row for row in history if id(row) not in release_ids]
        overflow = max(0, len(remaining) - _min_stay_cap(window, cfg))
        release_ids.update(id(row) for row in remaining[:overflow])
    _min_stay_fade(window, [row for row in history if id(row) in release_ids])
    waiting = [row._ext_min_stay_until_mono for row in held if id(row) not in release_ids]
    if not waiting:
        _min_stay_disarm(window)
        return
    deadline = min(waiting)
    timer = getattr(window, '_ext_min_stay_timer', None)
    if timer is None:
        q = _qt()
        timer = q['QtCore'].QTimer(window)
        timer.setSingleShot(True)
        timer.setTimerType(q['Qt'].PreciseTimer)
        window_ref = weakref.ref(window)

        def expire():
            live = window_ref()
            if live is not None:
                _release_expired_min_stay(live)

        timer.timeout.connect(_safe_slot(expire))
        window._ext_min_stay_timer = timer
    if not timer.isActive() or getattr(window, '_ext_min_stay_deadline', None) != deadline:
        window._ext_min_stay_deadline = deadline
        timer.start(max(1, math.ceil(deadline - _min_stay_now())))


def _min_stay_promote(window, row):
    row._ext_min_stay_held = True
    row.alpha = 255
    row._fade_alpha_float = 255.0
    row._fade_alpha_debt = 0.0
    row._fade_expedite_factor = 1.0
    row._h16_exit_started_mono = 0.0
    row._h16_exit_progress = 0.0
    row._h51_exit_progress = 0.0
    row._h72_exit_begin_mono = 0.0
    if hasattr(row, '_h62_decay_expired'):
        row._h62_decay_expired = False
    window.history_lines.append(row)


def _patch_min_line_stay(module_globals):
    window_cls, row_cls = module_globals.get('LyricWindow'), module_globals.get('FadingLine')
    if window_cls is None or getattr(window_cls, '_ext_min_line_stay_patched', False):
        return
    window_cls._ext_min_line_stay_patched = True

    start_pre, stop_pre = getattr(window_cls, 'start_lyric', None), getattr(window_cls, 'stop_lyric', None)
    if callable(start_pre):
        @functools.wraps(start_pre)
        def start(window, *args, **kwargs):
            _min_stay_disarm(window)
            result = start_pre(window, *args, **kwargs)
            _min_stay_stamp(window, _min_stay_now())
            return result
        window_cls.start_lyric = start

    if callable(stop_pre):
        @functools.wraps(stop_pre)
        def stop(window, *args, **kwargs):
            _min_stay_disarm(window)
            window._ext_min_stay_stopping = True
            try:
                return stop_pre(window, *args, **kwargs)
            finally:
                window._ext_min_stay_stopping = False
                window._ext_line_birth_mono = None
        window_cls.stop_lyric = stop

    history_pre = getattr(window_cls, '_make_history_line', None)
    if callable(history_pre):
        @functools.wraps(history_pre)
        def make_history(window, *args, **kwargs):
            row = history_pre(window, *args, **kwargs)
            if row is not None:
                row._ext_min_stay_window = weakref.ref(window)
                cfg = min_line_stay_cfg()
                birth = getattr(window, '_ext_line_birth_mono', None)
                if (cfg['enabled'] and cfg['min_ms'] and birth is not None
                        and getattr(window, '_ext_line_birth_index', None) == window.displayed_line_index):
                    row._ext_min_stay_birth_mono = birth
                    row._ext_min_stay_until_mono = birth + cfg['min_ms']
            return row
        window_cls._make_history_line = make_history

    check_pre = getattr(window_cls, 'check_lyric_time', None)
    if callable(check_pre):
        @functools.wraps(check_pre)
        def check(window, *args, **kwargs):
            prev_idx = getattr(window, 'displayed_line_index', -1)
            prev_fading_ids = {id(row) for row in getattr(window, 'fading_lines', ())}
            prev_seek = (getattr(window, '_last_visual_seek_mono', None),
                         getattr(window, '_last_sync_seek_serial', None))
            prev_timeline = getattr(window, 'lyric_timeline', None)
            prior_guard = getattr(window, '_ext_min_stay_fade_guard', None)
            window._ext_min_stay_fade_guard = prev_fading_ids
            try:
                result = check_pre(window, *args, **kwargs)
            finally:
                window._ext_min_stay_fade_guard = prior_guard
            now = _min_stay_now()
            idx = getattr(window, 'displayed_line_index', -1)
            seek = (getattr(window, '_last_visual_seek_mono', None),
                    getattr(window, '_last_sync_seek_serial', None))
            seek_changed = prev_seek[0] != seek[0] or (prev_seek[1] is not None and prev_seek[1] != seek[1])
            replaced = prev_timeline is not getattr(window, 'lyric_timeline', None)
            interrupted = seek_changed or replaced or (idx != prev_idx and prev_idx >= 0 and idx != prev_idx + 1)
            if idx != prev_idx or interrupted or getattr(window, '_ext_line_birth_mono', None) is None:
                _min_stay_stamp(window, now)
            if prev_idx >= 0 and idx == prev_idx + 1 and not interrupted:
                cfg = min_line_stay_cfg()
                moved = [row for row in window.fading_lines if id(row) not in prev_fading_ids
                         and _min_stay_pending(row, now, cfg)]
                if moved:
                    ids = {id(row) for row in moved}
                    window.fading_lines[:] = [row for row in window.fading_lines if id(row) not in ids]
                    for row in moved:
                        _min_stay_promote(window, row)
                    window.update()
            _release_expired_min_stay(window, now, force=interrupted)
            return result
        window_cls.check_lyric_time = check

    limit_pre = getattr(window_cls, '_enforce_fade_exit_limit', None)
    if callable(limit_pre):
        @functools.wraps(limit_pre)
        def limit(window, *args, **kwargs):
            previous = getattr(window, '_ext_min_stay_fade_guard', None)
            if previous is None:
                return limit_pre(window, *args, **kwargs)
            now = _min_stay_now()
            rows = list(window.fading_lines)
            cfg = min_line_stay_cfg()
            protected = {id(row) for row in rows if id(row) not in previous and _min_stay_pending(row, now, cfg)}
            if not protected:
                return limit_pre(window, *args, **kwargs)
            # Keep the outgoing row available for the post-tick handoff even
            # when the host temporarily sets the pressure fade budget to zero.
            window.fading_lines = [row for row in rows if id(row) not in protected]
            try:
                return limit_pre(window, *args, **kwargs)
            finally:
                survivors = {id(row) for row in window.fading_lines} | protected
                window.fading_lines = [row for row in rows if id(row) in survivors]
        window_cls._enforce_fade_exit_limit = limit

    decay_pre = module_globals.get('_h62_decay_progress')
    if callable(decay_pre):
        @functools.wraps(decay_pre)
        def decay_progress(row, *args, **kwargs):
            if getattr(row, '_ext_min_stay_held', False):
                return 0.0
            return decay_pre(row, *args, **kwargs)
        module_globals['_h62_decay_progress'] = decay_progress

    release_pre = getattr(window_cls, '_release_history_lines', None)
    if callable(release_pre):
        @functools.wraps(release_pre)
        def release(window, count=None):
            history = window.history_lines
            if not history or not getattr(window, 'full_text', None) or getattr(window, '_ext_min_stay_stopping', False):
                _min_stay_disarm(window)
                return release_pre(window, count)
            amount = len(history) if count is None else max(0, min(len(history), int(count)))
            cfg = min_line_stay_cfg()
            if not amount or not cfg['enabled'] or not cfg['min_ms']:
                return release_pre(window, count)
            now = _min_stay_now()
            mandatory = max(0, len(history) - _min_stay_cap(window, cfg))
            rows = list(history[:mandatory])
            for row in history[mandatory:]:
                if len(rows) >= max(amount, mandatory):
                    break
                if _min_stay_pending(row, now, cfg):
                    row._ext_min_stay_held = True
                else:
                    rows.append(row)
            _min_stay_fade(window, rows)
            _release_expired_min_stay(window, now)
            return len(rows)
        window_cls._release_history_lines = release

    expedite_pre = getattr(row_cls, 'expedite_fade', None)
    if callable(expedite_pre):
        @functools.wraps(expedite_pre)
        def expedite(row, factor=module_globals.get('NETEASE_FADE_EXIT_EXPEDITE_FACTOR', 1.35)):
            ref = getattr(row, '_ext_min_stay_window', None)
            window = ref() if ref is not None else None
            birth = getattr(row, '_ext_min_stay_birth_mono', None)
            if window is not None and birth is not None and len(window.fading_lines) <= 4:
                cfg = min_line_stay_cfg()
                if cfg['enabled'] and _min_stay_now() - birth < cfg['min_ms'] * 1.4:
                    try:
                        factor = min(float(factor), 1.35)
                    except (TypeError, ValueError):
                        factor = 1.35
            return expedite_pre(row, factor)
        row_cls.expedite_fade = expedite


def _install_min_line_stay_ui(panel):
    if getattr(panel, '_ext_min_line_stay_check', None) is not None:
        return
    q = _qt()
    widgets = q['QtWidgets']
    combo = getattr(panel, 'h12_exit_combo', None)
    card = combo.parentWidget() if combo is not None else None
    while card is not None and card is not panel and card.objectName() != 'settingsCard':
        card = card.parentWidget()
    layout = card.layout() if card is not None and card is not panel else None
    if layout is None:
        layout = getattr(panel, 'motion_layout', None)
        if layout is None:
            tab = panel.main_tabs.widget(2)
            page = tab.widget() if hasattr(tab, 'widget') else tab
            layout = page.layout() if page is not None else None
    if layout is None:
        return
    cfg = min_line_stay_cfg()
    block = widgets.QWidget(layout.parentWidget())
    block.setStyleSheet('QWidget, QCheckBox, QLabel { background: transparent; }')
    v = widgets.QVBoxLayout(block)
    v.setContentsMargins(0, 0, 0, 0)
    row = widgets.QHBoxLayout()
    check = widgets.QCheckBox('每句最小出场停留', block)
    check.setChecked(cfg['enabled'])
    value = widgets.QSpinBox(block)
    value.setRange(0, 5000)
    value.setSingleStep(100)
    value.setSuffix(' ms')
    value.setValue(cfg['min_ms'])
    value.setEnabled(check.isChecked())
    row.addWidget(check)
    row.addWidget(value)
    row.addStretch()
    v.addLayout(row)
    hint = widgets.QLabel('连唱时新句准时出场，旧句停留到设定时长再退场。切歌或拖动进度条会立即释放。', block)
    hint.setObjectName('trackDetail')
    hint.setWordWrap(True)
    v.addWidget(hint)
    slider = getattr(panel, 'h70_exit_flavor_slider', None)
    slider_layout = _layout_containing(slider) if slider is not None else None
    at = next((i + 1 for i in range(layout.count()) if layout.itemAt(i).layout() is slider_layout
               and slider_layout is not None), layout.count())
    layout.insertWidget(at, block)
    panel._ext_min_line_stay_check = check

    def changed():
        try:
            save_min_line_stay_cfg(enabled=check.isChecked(), min_ms=value.value())
        except Exception as exc:
            _settings_save_failed(panel, '最小停留时间', exc)
            return
        value.setEnabled(check.isChecked())
        window = getattr(panel, 'lyric_window', None)
        if window is not None:
            _release_expired_min_stay(window)

    check.toggled.connect(_safe_slot(changed))
    value.valueChanged.connect(_safe_slot(changed))


_TYPOGRAPHY_REROLLS = OrderedDict()


def _typography_base_pt(window):
    font = getattr(window, '_h51_base_font', None) or getattr(window, 'font', None)
    size = font.pointSize() if font is not None else 0
    return max(LINE_SIZE_MIN_PT, min(LINE_SIZE_MAX_PT, int(size if size > 0 else 25)))


def _typography_line_pt(window, cfg=None):
    cfg = line_size_cfg() if cfg is None else cfg
    if cfg.get('enabled'):
        size, _, _, _ = _line_size_pick(window, cfg)
        if size:
            return size
    return _typography_base_pt(window)


def _typography_char_range(cfg, line_pt):
    if cfg.get('scope') == 'absolute':
        lo = max(CHAR_SIZE_MIN_PT, min(CHAR_SIZE_MAX_PT, _as_int(cfg.get('min_pt'), 22)))
        hi = max(lo, min(CHAR_SIZE_MAX_PT, _as_int(cfg.get('max_pt'), 40)))
    else:
        delta = max(5, min(80, _as_int(cfg.get('delta_pct'), 25)))
        lo = max(CHAR_SIZE_MIN_PT, min(CHAR_SIZE_MAX_PT, round(line_pt * (1.0 - delta / 200.0))))
        hi = min(CHAR_SIZE_MAX_PT, max(lo + 1, round(line_pt * (1.0 + delta / 100.0))))
    return lo, hi


def _typography_prepare(original):
    @functools.wraps(original)
    def prepare(window, *args, **kwargs):
        line_cfg, char_cfg = line_size_cfg(), char_size_cfg()
        size = _typography_line_pt(window, line_cfg)
        if char_cfg.get('enabled'):
            size = _typography_char_range(char_cfg, size)[0]
        window._h51_size_range_enabled = bool(line_cfg.get('enabled') or char_cfg.get('enabled'))
        window._h51_font_min_pt = window._h51_font_max_pt = size
        return original(window, *args, **kwargs)
    return prepare


def _typography_schedule_atlas(original, window, visual_style, prewarm_only, font_type):
    chars, lines = char_size_cfg(), line_size_cfg()
    if lines.get('enabled') and not (chars.get('enabled') and chars.get('scope') == 'absolute'):
        # Mixed per-line point sizes use the existing row atlases.
        window._song_fragment_atlas_desired_key = None
        window._song_fragment_atlas_pending_key = None
        window._song_fragment_atlas_deferred = False
        return 'ext-line-size-row-atlas'
    if chars.get('enabled'):
        if visual_style is None:
            visual_style = (window.font, window.text_color, window.glow_color)
        if isinstance(visual_style, tuple) and len(visual_style) == 3:
            font, text_color, glow_color = visual_style
            font = font_type(font)
            font.setPointSize(_typography_char_range(chars, _typography_base_pt(window))[0])
            visual_style = (font, text_color, glow_color)
    return original(window, visual_style=visual_style, prewarm_only=prewarm_only)


def _typography_apply_now(panel, reason):
    window = getattr(panel, 'lyric_window', None)
    if window is not None:
        window._h51_line_style_token = None
        window._audio_emphasis_latched_scales = []
        window._audio_emphasis_target_scales = []
    apply_style = getattr(panel, '_apply_active_visual_style_live', None)
    if callable(apply_style):
        apply_style(reason=reason)
    if window is not None:
        window._h51_line_style_token = None
        prepare = _G.get('_h51_prepare_line_typography')
        if callable(prepare):
            prepare(window)
        inject_char_scales(window)
        schedule = getattr(window, '_schedule_song_fragment_atlas', None)
        if callable(schedule):
            schedule()
        correct = globals().get('_screen_guard_correct_active')
        if callable(correct):
            correct(window)
        window.update()
    refresh = getattr(panel, '_ext_typography_refresh', None)
    if callable(refresh):
        refresh()


def _typography_reroll(panel, layer):
    identity = _clean(_LINE_SIZE_TRACK.get('identity') or '')
    if layer == 0:
        for key in tuple(_LINE_SIZE_CACHE):
            if key[0] == identity:
                _LINE_SIZE_CACHE.pop(key, None)
    else:
        _TYPOGRAPHY_REROLLS[identity] = _TYPOGRAPHY_REROLLS.get(identity, 0) + 1
        _TYPOGRAPHY_REROLLS.move_to_end(identity)
        if len(_TYPOGRAPHY_REROLLS) > 256:
            _TYPOGRAPHY_REROLLS.popitem(last=False)
    _typography_apply_now(panel, 'typography-reroll')


_TYPOGRAPHY_CARD_QSS = """
QFrame#extTypographyHierarchyCard {
    background-color: rgba(28, 34, 48, 215); border: 1px solid rgba(255,255,255,28); border-radius: 10px;
}
QFrame#extTypographyHierarchyCard QCheckBox, QFrame#extTypographyHierarchyCard QLabel {
    background: transparent;
}
QFrame#extTypographyHierarchyCard QPushButton {
    background: #222a3a; color: #edf1fb; border: 1px solid #3a465e; border-radius: 6px; padding: 4px 10px;
}
QFrame#extTypographyHierarchyCard QPushButton:hover { background: #303d57; }
QFrame#extTypographyHierarchyCard QLabel[typographyChip="true"],
QDialog#extTypographyDialog QLabel[typographyChip="true"] {
    background-color: rgba(92, 124, 200, 28); border: 1px solid rgba(146,168,226,38);
    border-radius: 8px; padding: 5px 8px; color: #dbe5fb;
}
QLabel[typographyMuted="true"] { color: #98a4bb; }
"""

_TYPOGRAPHY_DIALOG_QSS = """
QDialog#extTypographyDialog { background: #141822; color: #edf1fb; }
QDialog#extTypographyDialog QLabel, QDialog#extTypographyDialog QCheckBox {
    color: #edf1fb; background: transparent;
}
QDialog#extTypographyDialog QLabel[typographyMuted="true"] { color: #98a4bb; }
QDialog#extTypographyDialog QFrame[typographySurface="true"] {
    background: #1c2230; border: 1px solid rgba(255,255,255,26); border-radius: 10px;
}
QDialog#extTypographyDialog QTabWidget::pane {
    background: #171d29; border: 1px solid rgba(255,255,255,26); border-radius: 10px;
}
QDialog#extTypographyDialog QTabBar::tab {
    background: #202737; color: #b9c5dc; padding: 9px 17px; margin-right: 4px;
    border-top-left-radius: 7px; border-top-right-radius: 7px;
}
QDialog#extTypographyDialog QTabBar::tab:selected { background: #303c5a; color: #ffffff; }
QDialog#extTypographyDialog QPushButton, QDialog#extTypographyDialog QComboBox,
QDialog#extTypographyDialog QSpinBox, QDialog#extTypographyDialog QLineEdit {
    background: #222a3a; color: #edf1fb; border: 1px solid #3a465e; border-radius: 7px; padding: 6px 9px;
}
QDialog#extTypographyDialog QPushButton:hover { background: #303d57; }
QDialog#extTypographyDialog QPushButton#extTypographyApply { background: #5b8cff; color: #111827; font-weight: bold; }
QDialog#extTypographyDialog QPushButton#extTypographyApply:hover { background: #7ba2ff; }
QDialog#extTypographyDialog QComboBox QAbstractItemView, QDialog#extTypographyDialog QTableWidget {
    background: #161c28; alternate-background-color: #1c2433; color: #e7edfb;
    selection-background-color: #344c7d; selection-color: #ffffff; gridline-color: #30394b;
    border: 1px solid #343e54;
}
QDialog#extTypographyDialog QHeaderView::section {
    background: #232d40; color: #d9e3f6; border: 0; padding: 7px;
}
QDialog#extTypographyDialog QScrollArea#extTypographyCanvas,
QDialog#extTypographyDialog QLabel#extTypographyPreview { background: #1c2230; }
"""


def _typography_summary(lines, chars):
    line_label = ('相对 ±%s%%' % lines.get('delta_pct', 25) if lines.get('mode', 'relative') == 'relative'
                  else '%s–%spt' % (lines.get('min_pt', 18), lines.get('max_pt', 40)))
    char_label = ('叠加 %s%%' % chars.get('delta_pct', 25) if chars.get('scope', 'relative') != 'absolute'
                  else '绝对 %s–%spt' % (chars.get('min_pt', 22), chars.get('max_pt', 40)))
    return (line_label if lines.get('enabled') else '未启用 · ' + line_label,
            char_label if chars.get('enabled') else '未启用 · ' + char_label,
            bool(chars.get('enabled') and chars.get('scope') == 'absolute'))


def _typography_mute(label, muted):
    if label.property('typographyMuted') != muted:
        label.setProperty('typographyMuted', muted)
        style = label.style()
        style.unpolish(label)
        style.polish(label)


# limbus-official-footer-v1
# Optional, first-party community extension. Do not check for updates on startup.
_COMMUNITY_LIMIT = 4 * 1024 * 1024


def _community_version(text):
    if not isinstance(text, str) or not re.fullmatch(r'[0-9]{1,6}(?:\.[0-9]{1,6}){2}', text):
        raise ValueError('插件版本格式无效')
    return tuple(map(int, text.split('.')))


def _community_metadata(raw):
    info = json.loads(raw.decode('utf-8-sig'))
    if (not isinstance(info, dict) or info.get('id') != 'community'
            or info.get('entry') != 'community_plugin.py'):
        raise ValueError('插件入口无效')
    _community_version(info.get('version'))
    if _community_version(info.get('min_host')) > _community_version(PROJECT_RELEASE_VERSION):
        raise ValueError('请先升级巴士提词器，再安装此版本插件')
    return info


def _community_archive(data, item):
    import hashlib
    import stat
    import zipfile
    if not 0 < len(data) <= _COMMUNITY_LIMIT or len(data) != item['size']:
        raise ValueError('插件大小不符')
    if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), item['sha256'].lower()):
        raise ValueError('插件 SHA-256 校验失败')
    # The distribution is flat. No extractall, session files, NTFS streams or aliases.
    files, names = {}, set()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > 64 or sum(z.file_size for z in entries) > 2 * _COMMUNITY_LIMIT:
            raise ValueError('插件解压体积或文件数量超限')
        for z in entries:
            name = z.orig_filename
            key = name.casefold()
            if (not re.fullmatch(r'[\w-][\w.-]{0,118}\.(?:py|json|txt)', name)
                    or '..' in name or key in names or key == 'session.json'
                    or stat.S_IFMT(z.external_attr >> 16) not in (0, stat.S_IFREG)
                    or z.external_attr & 0x410 or z.flag_bits & 1
                    or re.fullmatch(r'con|prn|aux|nul|(?:com|lpt)[0-9¹²³]', key.split('.')[0])):
                raise ValueError('插件压缩包包含不安全的文件')
            names.add(key)
        for z in entries:
            files[z.filename] = archive.read(z)
    if (not files.get('community_plugin.py') or not files.get('plugin.json')
            or _community_metadata(files['plugin.json'])['version'] != item['version']):
        raise ValueError('插件文件不完整或版本不符')
    return files


def _community_download(installed='', request_get=None):
    if request_get is None:
        from requests import get as request_get

    def fetch(url, limit):
        if not isinstance(url, str) or not re.fullmatch(
                r'https://aiwuxian\.cc/app/plugins/(?:[\w-]+/)*[\w-][\w.-]*', url, re.ASCII):
            raise ValueError('仅支持官网插件目录')
        with request_get(url, stream=True, allow_redirects=False, timeout=(5, 15)) as resp:
            if resp.status_code != 200:
                raise ValueError('官网插件下载失败，请稍后再试')
            buf = bytearray()
            for chunk in resp.iter_content(65536):
                if len(buf) + len(chunk) > limit:
                    raise ValueError('插件下载超过大小限制')
                buf.extend(chunk)
            return bytes(buf)

    manifest = json.loads(fetch(PROJECT_COMMUNITY_MANIFEST_URL, 65536).decode('utf-8-sig'))
    item = manifest['pc']
    version = _community_version(item['version'])
    if installed and version <= _community_version(installed):
        return None
    if (type(item['size']) is not int or not 0 < item['size'] <= _COMMUNITY_LIMIT
            or not re.fullmatch('[A-Fa-f0-9]{64}', item['sha256'])):
        raise ValueError('官网插件清单无效')
    return _community_archive(fetch(item['url'], item['size']), item)


def _community_track(panel):
    result = dict(title='', artist='', album='', platform='其他')
    try:
        player = panel.player_combo.currentText()
    except Exception:
        player = ''
    try:
        bridge = _SPLAYER.get('bridge')
        if bridge and (_splayer_enabled_fast() or player == SPLAYER_PLAYER_NAME):
            state = bridge.get_clock_snapshot() or {}
            if state.get('title') and not state.get('is_finished'):
                return dict(title=str(state['title']), artist=str(state.get('artist') or ''),
                            album=str(state.get('album') or ''), platform='SPlayer-Next')
    except Exception:
        pass
    try:
        state = panel.media_sync.snapshot() or {}
        if state.get('media_title'):
            result.update(title=str(state['media_title']), artist=str(state.get('media_artist') or ''),
                          album=str(state.get('media_album') or state.get('album') or ''))
            player = str(state.get('media_source') or '') + ' ' + player
    except Exception:
        pass
    try:
        if not result['title']:
            for name, attr in (('title', '_loaded_song'), ('artist', '_loaded_artist'), ('album', '_loaded_album')):
                result[name] = str(getattr(panel, attr, '') or '')
        for platform, aliases in (
                ('SPlayer-Next', ('splayer',)), ('网易云音乐', ('网易云', 'cloudmusic')),
                ('QQ音乐', ('qq音乐', 'qqmusic')), ('酷狗音乐', ('酷狗', 'kugou')),
                ('Spotify', ('spotify',)), ('Apple Music', ('apple music', 'applemusic'))):
            if any(alias in player.casefold() for alias in aliases):
                result['platform'] = platform
                break
    except Exception:
        pass
    return result


class _CommunityManager:
    def __init__(self, panel):
        from pathlib import Path
        self.panel = panel
        self.root = Path(_config_root()) / 'plugins' / 'community'
        self.backup = self.root.with_name('.community-previous')
        self.module = self.button = self.status = None
        self.version = ''
        self.busy = False
        self._card()
        try:
            self._check_paths()
            if (self.root / 'community_plugin.py').is_file():
                self._load()
            self._status()
        except Exception as exc:
            self._status('本地插件加载失败，可重新安装或卸载')
            log('乐友广场本地加载失败', exc=exc)

    def _check_paths(self):
        for path in (self.root.parent, self.root, self.backup):
            if path.is_symlink() or getattr(os.path, 'isjunction', lambda _: False)(path):
                raise ValueError('插件目录不能是链接')

    def _card(self):
        W = _qt()['QtWidgets']
        anchor = getattr(self.panel, 'h12_update_status', None)
        if anchor is None:
            return
        update = anchor.parentWidget()
        while update is not None and update.objectName() != 'settingsCard':
            update = update.parentWidget()
        layout, index = _layout_slot(update)
        if not isinstance(layout, W.QVBoxLayout):
            layout, index = _layout_slot(anchor)
        if not isinstance(layout, W.QVBoxLayout):
            return
        card = W.QFrame()
        card.setObjectName('settingsCard')
        box = W.QVBoxLayout(card)
        title = W.QLabel('扩展插件 · 巴士乐友广场（可选）')
        title.setObjectName('cardTitle')
        box.addWidget(title)
        self.status = W.QLabel()
        self.status.setTextFormat(_qt()['Qt'].PlainText)
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        row = W.QHBoxLayout()
        box.addLayout(row)
        self.buttons = []
        for text, fn in (('下载并安装插件', self.download), ('打开乐友广场', self.open),
                         ('检查插件更新', self.download), ('卸载插件', self.uninstall)):
            button = W.QPushButton(text)
            button.clicked.connect(_safe_slot(fn))
            row.addWidget(button)
            self.buttons.append(button)
        row.addStretch()
        layout.insertWidget(index + 1, card)

    def _status(self, detail=''):
        if self.status is None:
            return
        active = bool(self.module)
        state = ('已安装 v' + self.version if active else
                 '插件未加载' if self.root.exists() else '未安装（不影响正常听歌）')
        self.status.setText(state + (' · ' + detail if detail else ''))
        for button, visible in zip(self.buttons, (not active, active, active, self.root.exists() or self.backup.exists())):
            button.setVisible(visible)
            button.setEnabled(not self.busy)

    def add_entry(self, callback):
        if self.button is not None:
            return
        anchor = getattr(self.panel, '_ext_feedback_btn', None)
        row, index = _layout_slot(anchor)
        if row is None:
            raise RuntimeError('找不到底部操作栏')
        q = _qt()
        self.button = q['QtWidgets'].QPushButton('🎵 乐友广场')
        self.button.setObjectName('extCommunityEntryBtn')
        self.button.setCursor(q['Qt'].PointingHandCursor)
        self.button.clicked.connect(_safe_slot(callback))
        row.insertWidget(index, self.button)
        self.panel._ext_community_btn = self.button

    def remove_entry(self):
        button, self.button = self.button, None
        if button is not None:
            self.panel._ext_community_btn = None
            button.hide()
            button.setParent(None)
            button.deleteLater()

    def _load(self):
        import importlib.util
        if self.module:
            return
        entry = self.root / 'community_plugin.py'
        info = self.root / 'plugin.json'
        if entry.is_symlink() or info.is_symlink():
            raise ValueError('插件文件不能是链接')
        metadata = _community_metadata(info.read_bytes())
        spec = importlib.util.spec_from_file_location('limbus_community_plugin', str(entry))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if not all(callable(getattr(module, name, None)) for name in ('install', 'uninstall', 'open_window')):
            raise ValueError('缺少插件接口')
        self.module = module
        try:
            module.install(dict(api_base=PROJECT_COMMUNITY_API_BASE, config_dir=str(self.root),
                                qt=dict(_qt()), get_current_track=lambda: _community_track(self.panel),
                                add_entry_button=self.add_entry, remove_entry_button=self.remove_entry))
            self.version = metadata['version']
        except Exception:
            self._unload()
            raise

    def _unload(self):
        module, self.module = self.module, None
        self.version = ''
        try:
            if module:
                module.uninstall()
        except Exception as exc:
            log('关闭可选插件失败', exc=exc)
        finally:
            self.remove_entry()

    def open(self):
        if self.module:
            self.module.open_window()

    @staticmethod
    def _erase(path):
        import shutil
        if path.is_dir():
            (path / 'session.json').unlink(missing_ok=True)
            shutil.rmtree(path)

    def _activate(self, files):
        """Publish only a complete verified tree. Restore the old version on import failure."""
        import tempfile
        self._check_paths()
        root, backup = self.root, self.backup
        root.parent.mkdir(parents=True, exist_ok=True)
        if backup.exists() and not root.exists():
            os.replace(backup, root)
        self._erase(backup)
        with tempfile.TemporaryDirectory(dir=root.parent, prefix='.community-') as tmp:
            for name, data in files.items():
                with open(os.path.join(tmp, name), 'xb') as out:
                    out.write(data)
            previous = bool(self.module)
            self._unload()
            try:
                if root.exists():
                    os.replace(root, backup)
                try:
                    os.replace(tmp, root)
                    self._load()
                    # The plugin reads credentials only on open. Keep the original ACL.
                    old_session = backup / 'session.json'
                    if old_session.is_file() and not old_session.is_symlink():
                        os.replace(old_session, root / 'session.json')
                except Exception:
                    self._unload()
                    self._erase(root)
                    if backup.exists():
                        os.replace(backup, root)
                    raise
            except Exception:
                if previous:
                    self._load()
                raise
        self._erase(backup)
        self._status('已生效')

    def uninstall(self):
        if self.busy:
            return
        self._unload()
        try:
            self._check_paths()
            self._erase(self.root)
            self._erase(self.backup)
            self._status()
        except Exception as exc:
            log('删除可选插件失败', exc=exc)
            self._status('文件未清理完毕，请关闭占用后重试卸载')

    def download(self):
        import queue
        if self.busy:
            return
        installed = self.version
        results = queue.SimpleQueue()

        def worker():
            try:
                results.put((_community_download(installed), ''))
            except Exception as exc:
                message = str(exc) if type(exc) is ValueError else '下载失败，请检查网络或稍后再试'
                results.put((None, message))

        def poll():
            try:
                files, message = results.get_nowait()
            except queue.Empty:
                return
            timer.stop()
            timer.deleteLater()
            self.busy = False
            if files is None:
                self._status(message or '已是最新版本')
                return
            try:
                self._activate(files)
            except Exception as exc:
                log('安装可选插件失败', exc=exc)
                self._status('安装失败，请检查目录权限和插件版本')

        timer = _qt()['QtCore'].QTimer(self.panel)
        timer.timeout.connect(_safe_slot(poll))
        threading.Thread(target=worker, daemon=True, name='CommunityDownload').start()
        self.busy = True
        self._status('正在检查并校验官网插件…')
        timer.start(100)


def _install_community_manager(panel):
    if getattr(panel, '_ext_community_manager', None) is None:
        panel._ext_community_manager = _CommunityManager(panel)
    return panel._ext_community_manager


def _cleanup_legacy_author_footer(panel):
    q = _qt()
    W = q['QtWidgets']
    footer_row = None
    for name in ('feedback_btn', 'support_btn', 'tutorial_btn'):
        button = getattr(panel, name, None)
        if button is None:
            continue
        button.hide()
        button.setEnabled(False)
        try:
            button.clicked.disconnect()
        except (TypeError, RuntimeError):
            pass  # No remaining connections on a repeated installation.
        if footer_row is None:
            layout = _layout_containing(button)
            if isinstance(layout, W.QHBoxLayout):
                footer_row = layout

    def ignore_legacy_action(*_args, **_kwargs):
        return None

    for name in ('_show_feedback_dialog', '_show_support_dialog', '_open_software_tutorial'):
        if hasattr(panel, name):
            setattr(panel, name, ignore_legacy_action)
    for name in ('footerHint', 'freeNotice'):
        for label in panel.findChildren(W.QLabel, name):
            label.hide()

    if footer_row is None or getattr(panel, '_ext_official_hub_btn', None) is not None:
        return
    note = W.QLabel('LimbusLyric · 官方发布页 aiwuxian.cc/app')
    note.setObjectName('extFooterNote')
    note.setStyleSheet('color: #7d7679; font-size: 11px; background: transparent;')
    note.setWordWrap(True)
    hub = W.QPushButton('官网发布页 · 🥤请喝可乐')
    hub.setObjectName('extOfficialHubBtn')
    hub.setToolTip('打开官方发布页：查看更新目录、下载电脑/安卓新版，或请作者喝一瓶 3 元可乐')
    hub.setCursor(q['Qt'].PointingHandCursor)
    hub.setStyleSheet("""
        QPushButton#extOfficialHubBtn {
            color: #efc5cb; background: rgba(48, 33, 41, 210);
            border: 1px solid rgba(181, 125, 136, 105); border-radius: 8px;
            padding: 6px 12px; font-size: 12px; font-weight: 600;
        }
        QPushButton#extOfficialHubBtn:hover {
            color: #fff8f6; background: #563741; border-color: #b57d88;
        }
        QPushButton#extOfficialHubBtn:pressed { background: #402932; }
    """)

    def open_official_page(*_args):
        q['QtGui'].QDesktopServices.openUrl(q['QtCore'].QUrl('https://aiwuxian.cc/app/'))

    hub.clicked.connect(_safe_slot(open_official_page))
    feedback_entry = _feedback_entry_button(panel, panel, 'extFeedbackEntryBtn')
    guide_btn = _beginner_guide_button(panel, panel, 'extBeginnerGuideBtn')
    footer_row.insertWidget(0, note, 1)
    footer_row.insertWidget(1, feedback_entry)
    footer_row.insertWidget(2, guide_btn)
    footer_row.insertWidget(3, hub)
    panel._ext_feedback_btn = feedback_entry
    panel._ext_beginner_guide_btn = guide_btn
    panel._ext_official_hub_btn = hub


def _install_typography_hierarchy_ui(panel):
    if getattr(panel, '_ext_typography_card', None) is not None:
        return True
    anchor = getattr(panel, 'h51_size_range_check', None)
    if anchor is None or _layout_containing(anchor) is None:
        return False
    widgets = _qt()['QtWidgets']
    card = widgets.QFrame(anchor.parentWidget())
    card.setObjectName('extTypographyHierarchyCard')
    card.setStyleSheet(_TYPOGRAPHY_CARD_QSS)
    layout = widgets.QVBoxLayout(card)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(7)
    chain = widgets.QLabel(card)
    chain.setWordWrap(True)
    chain.setProperty('typographyChip', True)
    layout.addWidget(chain)
    controls = []
    for i, title in enumerate(('② 每行随机', '③ 每字随机')):
        row = widgets.QHBoxLayout()
        check = widgets.QCheckBox(title, card)
        summary = widgets.QLabel(card)
        summary.setWordWrap(False)
        summary.setProperty('typographyChip', True)
        button = widgets.QPushButton('配置…', card)
        button.clicked.connect(_safe_slot(lambda _checked=False, tab=i: typography_hierarchy_dialog(panel, tab)))
        row.addWidget(check)
        row.addWidget(summary, 1)
        row.addWidget(button)
        if i == 1:
            reroll = widgets.QPushButton('换一组', card)
            reroll.clicked.connect(_safe_slot(lambda: _typography_reroll(panel, 1)))
            row.addWidget(reroll)
        layout.addLayout(row)
        controls.append((check, summary))
    if not _insert_widgets_near(anchor, [card]):
        card.deleteLater()
        return False
    old_min, old_max = getattr(panel, 'h51_size_min', None), getattr(panel, 'h51_size_max', None)
    old_layout = _layout_containing(old_min) if old_min is not None else None
    if old_layout is not None:
        for i in range(old_layout.count()):
            item = old_layout.itemAt(i).widget()
            if isinstance(item, widgets.QLabel) and item.text().strip() in ('每行字号范围：', '最小', '最大'):
                item.hide()
    for obsolete in (anchor, old_min, old_max, getattr(panel, '_ext_line_size_btn', None),
                     getattr(panel, '_ext_char_size_btn', None)):
        if obsolete is not None:
            obsolete.hide()
    _EXT_PANEL['ref'] = _weak(panel)
    panel._ext_typography_card = card

    def refresh():
        lines, chars = line_size_cfg(), char_size_cfg()
        line_label, char_label, covered = _typography_summary(lines, chars)
        base = panel.font_size.value()
        chain_line = '已被③接管' if covered else line_label
        chain.setText(f'① 基础 {base}pt  ›  ② {chain_line}  ›  ③ {char_label}')
        for (check, label), cfg, text in zip(controls, (lines, chars),
                                             ('已被 ③ 绝对范围接管' if covered else line_label, char_label)):
            blocked = check.blockSignals(True)
            try:
                check.setChecked(bool(cfg.get('enabled')))
            finally:
                check.blockSignals(blocked)
            label.setText(text)
        _typography_mute(controls[0][1], covered or not lines.get('enabled'))
        _typography_mute(controls[1][1], not chars.get('enabled'))
        reroll.setEnabled(bool(chars.get('enabled')))

    def toggle(section, enabled):
        changes = {'enabled': enabled}
        if section == 'char_size':
            changes['scope'] = char_size_cfg()['scope']
        if not _save_ui_settings(panel, '排版设置', {section: changes}):
            refresh()
            return
        _typography_apply_now(panel, 'typography-toggle')

    for (check, _), section in zip(controls, ('line_size', 'char_size')):
        check.toggled.connect(_safe_slot(lambda enabled, key=section: toggle(key, enabled)))
    panel.font_size.valueChanged.connect(_safe_slot(refresh))
    panel._ext_typography_refresh = refresh
    _STATE['line_size_ui'] = _STATE['char_size_ui'] = True
    refresh()
    return True


def typography_hierarchy_dialog(panel, initial_tab=0):
    from html import escape

    q = _qt()
    w, Qt = q['QtWidgets'], q['Qt']
    dlg = w.QDialog(panel)
    dlg.setObjectName('extTypographyDialog')
    dlg.setWindowTitle('字幕字号层级')
    dlg.setStyleSheet(_TYPOGRAPHY_DIALOG_QSS + _TYPOGRAPHY_CARD_QSS)
    dlg.resize(790, 650)
    root = w.QVBoxLayout(dlg)
    root.setContentsMargins(16, 16, 16, 16)
    root.setSpacing(10)
    chain = w.QHBoxLayout()
    labels = []
    for title in ('① 基础字号', '② 每行随机', '③ 每字随机'):
        tile = w.QFrame(dlg)
        tile.setProperty('typographySurface', True)
        tile_layout = w.QVBoxLayout(tile)
        tile_layout.addWidget(w.QLabel(title, tile))
        label = w.QLabel(tile)
        label.setWordWrap(True)
        label.setProperty('typographyChip', True)
        tile_layout.addWidget(label)
        labels.append(label)
        chain.addWidget(tile, 1)
    root.addLayout(chain)

    def spin(low, high, suffix):
        option = w.QSpinBox()
        option.setRange(low, high)
        option.setSuffix(suffix)
        return option

    def combo(items):
        option = w.QComboBox()
        for key, label in items:
            option.addItem(label, key)
        return option

    def control_row(layout, *items):
        row = w.QHBoxLayout()
        for item in items:
            row.addWidget(w.QLabel(item) if isinstance(item, str) else item)
        row.addStretch()
        layout.addLayout(row)

    def select(widget, value):
        widget.setCurrentIndex(max(0, widget.findData(value)))

    tabs = w.QTabWidget(dlg)
    root.addWidget(tabs, 1)
    line_page, char_page = w.QWidget(), w.QWidget()
    tabs.addTab(line_page, '每行随机字号')
    tabs.addTab(char_page, '每字随机字号')
    lines_layout, chars_layout = w.QVBoxLayout(line_page), w.QVBoxLayout(char_page)
    line_cfg, char_cfg = line_size_cfg(), char_size_cfg()
    identity, song = _current_track_identity(panel)
    track_keys = _line_size_track_keys(identity, song)
    visible_lines = _loaded_lyric_lines(panel)
    overrides = line_size_overrides_for(identity, song, line_cfg)
    line_on = w.QCheckBox('启用每行随机')
    line_mode, distribution = combo(LINE_SIZE_MODES), combo(LINE_SIZE_DISTRIBUTIONS)
    line_lo, line_hi = (spin(LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT, ' pt') for _ in range(2))
    line_delta = spin(0, 90, ' %')
    control_row(lines_layout, line_on, '范围模式', line_mode, '随机分布', distribution)
    control_row(lines_layout, '绝对范围', line_lo, '至', line_hi, '相对幅度', line_delta)

    table = w.QTableWidget(len(visible_lines), 4)
    table.setHorizontalHeaderLabels(('行', '本曲歌词', '最小 pt', '最大 pt'))
    table.verticalHeader().hide()
    table.setAlternatingRowColors(True)
    table.setSelectionMode(w.QAbstractItemView.ExtendedSelection)
    table.setSelectionBehavior(w.QAbstractItemView.SelectRows)
    table.horizontalHeader().setSectionResizeMode(1, w.QHeaderView.Stretch)
    table.setColumnWidth(0, 48)
    table.setColumnWidth(2, 86)
    table.setColumnWidth(3, 86)
    for row, (index, lyric) in enumerate(visible_lines):
        pair = overrides.get(str(index))
        sizes = pair[:2] if isinstance(pair, (list, tuple)) and len(pair) >= 2 else ('', '')
        for column, value in enumerate((index + 1, lyric, *sizes)):
            item = w.QTableWidgetItem(str(value))
            if column < 2:
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            table.setItem(row, column, item)
    lines_layout.addWidget(w.QLabel('单行覆盖优先于本页全局范围。留空的行跟随全局范围。'))
    lines_layout.addWidget(table, 1)
    if not visible_lines:
        lines_layout.addWidget(w.QLabel('加载歌曲后可配置单行覆盖。'))
    bulk_lo, bulk_hi = (spin(LINE_SIZE_MIN_PT, LINE_SIZE_MAX_PT, ' pt') for _ in range(2))
    bulk_lo.setValue(_as_int(line_cfg.get('min_pt'), 18))
    bulk_hi.setValue(_as_int(line_cfg.get('max_pt'), 40))
    bulk_apply, bulk_clear, line_reroll = (w.QPushButton(label) for label in ('应用到选中行', '清除选中行', '本曲重掷'))
    control_row(lines_layout, bulk_lo, bulk_hi, bulk_apply, bulk_clear, line_reroll)

    def bulk(clear=False):
        values = ('', '') if clear else tuple(str(x) for x in sorted((bulk_lo.value(), bulk_hi.value())))
        for index in table.selectionModel().selectedRows():
            for column, value in enumerate(values, 2):
                table.item(index.row(), column).setText(value)

    bulk_apply.clicked.connect(_safe_slot(bulk))
    bulk_clear.clicked.connect(_safe_slot(lambda: bulk(True)))

    char_on = w.QCheckBox('启用每字随机')
    scope = combo((('relative', '跟随第 2 层行字号相对起伏（叠加）'),
                   ('absolute', '独立绝对范围（覆盖基础与每行）')))
    char_delta = spin(5, 80, ' %')
    char_lo, char_hi = (spin(CHAR_SIZE_MIN_PT, CHAR_SIZE_MAX_PT, ' pt') for _ in range(2))
    char_mode = combo(CHAR_SIZE_MODES)
    avoid = w.QCheckBox('尽量避开相邻同字号')
    control_row(chars_layout, char_on, '字号关系', scope)
    relative_range, absolute_range = w.QWidget(), w.QWidget()
    for box, items in ((relative_range, ('相对起伏幅度', char_delta)),
                       (absolute_range, ('绝对范围', char_lo, '至', char_hi))):
        box_layout = w.QVBoxLayout(box)
        box_layout.setContentsMargins(0, 0, 0, 0)
        control_row(box_layout, *items)
        chars_layout.addWidget(box)
    char_reroll = w.QPushButton('本曲重掷')
    control_row(chars_layout, '随机模式', char_mode, avoid, char_reroll)
    preview_box = w.QFrame()
    preview_box.setProperty('typographySurface', True)
    preview_layout = w.QVBoxLayout(preview_box)
    sample = w.QLineEdit('流言蜚语一把烧光')
    sample.setMaxLength(32)
    sample.setPlaceholderText('输入预览文字')
    preview = w.QLabel()
    preview.setObjectName('extTypographyPreview')
    preview.setTextFormat(Qt.RichText)
    preview.setAlignment(Qt.AlignCenter)
    preview.setWordWrap(True)
    preview.setMinimumHeight(100)
    canvas = w.QScrollArea()
    canvas.setObjectName('extTypographyCanvas')
    canvas.setFrameShape(w.QFrame.NoFrame)
    canvas.setWidgetResizable(True)
    canvas.setWidget(preview)
    detail = w.QLabel()
    detail.setTextFormat(Qt.PlainText)
    detail.setWordWrap(True)
    detail.setObjectName('trackDetail')
    preview_layout.addWidget(sample)
    preview_layout.addWidget(canvas, 1)
    preview_layout.addWidget(detail)
    chars_layout.addWidget(preview_box, 1)
    preview_seed = [random.getrandbits(32)]

    def values():
        line_min, line_max = sorted((line_lo.value(), line_hi.value()))
        char_min, char_max = sorted((char_lo.value(), char_hi.value()))
        return (
            {'enabled': line_on.isChecked(), 'mode': line_mode.currentData(), 'min_pt': line_min,
             'max_pt': line_max, 'delta_pct': line_delta.value(), 'distribution': distribution.currentData()},
            {'enabled': char_on.isChecked(), 'scope': scope.currentData(), 'min_pt': char_min,
             'max_pt': char_max, 'delta_pct': char_delta.value(), 'mode': char_mode.currentData(),
             'avoid_adjacent_equal': avoid.isChecked()},
        )

    def selected_range(row):
        limits = [_clamp_pt(table.item(row, column).text().strip()) for column in (2, 3)]
        available = [value for value in limits if value]
        return [min(available), max(available)] if available else None

    def refresh():
        lines, chars = values()
        absolute = lines['mode'] == 'absolute'
        line_lo.setEnabled(absolute)
        line_hi.setEnabled(absolute)
        line_delta.setEnabled(not absolute)
        relative_range.setVisible(chars['scope'] == 'relative')
        absolute_range.setVisible(chars['scope'] == 'absolute')
        line_label, char_label, covered = _typography_summary(lines, chars)
        base = int(panel.font_size.value())
        labels[0].setText(f'{base} pt' + (' · 已被覆盖' if covered else ' · 兜底'))
        labels[1].setText('已被 ③ 绝对范围接管' if covered else line_label)
        labels[2].setText(char_label)
        _typography_mute(labels[0], covered)
        _typography_mute(labels[1], covered or not lines['enabled'])
        _typography_mute(labels[2], not chars['enabled'])
        line_pt = base
        if lines['enabled'] and not covered:
            chosen = selected_range(table.currentRow()) if table.currentRow() >= 0 else None
            if chosen is None:
                delta = lines['delta_pct'] / 100.0
                chosen = ((lines['min_pt'], lines['max_pt']) if absolute
                          else (_clamp_pt(base * (1.0 - delta)), _clamp_pt(base * (1.0 + delta))))
            line_pt = round(sum(chosen) / 2.0)
        text = sample.text() or '歌词字号预览'
        lo, hi = _typography_char_range(chars, line_pt) if chars['enabled'] else (line_pt, line_pt)
        sizes = (pick_char_sizes(text, lo, hi, chars['mode'], preview_seed[0], chars['avoid_adjacent_equal'])
                 if chars['enabled'] else [line_pt] * len(text))
        preview.setText(''.join(f'<span style="font-size:{size}pt;">{escape(ch) if not ch.isspace() else "&nbsp;"}</span>'
                                for ch, size in zip(text, sizes)))
        detail.setText(f'预览范围 {lo}–{hi} pt · ' + ' · '.join(
            f'{ch} {size}pt' for ch, size in zip(text, sizes) if not ch.isspace()))

    def populate(lines, chars):
        line_on.setChecked(bool(lines.get('enabled', False)))
        select(line_mode, lines.get('mode', 'relative'))
        select(distribution, lines.get('distribution', 'uniform'))
        line_lo.setValue(_as_int(lines.get('min_pt', 18), 18))
        line_hi.setValue(_as_int(lines.get('max_pt', 40), 40))
        line_delta.setValue(_as_int(lines.get('delta_pct', 25), 25))
        char_on.setChecked(bool(chars.get('enabled', False)))
        select(scope, chars.get('scope', 'relative'))
        select(char_mode, chars.get('mode', 'uniform'))
        char_delta.setValue(_as_int(chars.get('delta_pct', 25), 25))
        char_lo.setValue(_as_int(chars.get('min_pt', 22), 22))
        char_hi.setValue(_as_int(chars.get('max_pt', 40), 40))
        avoid.setChecked(bool(chars.get('avoid_adjacent_equal', True)))

    def reset():
        populate(_default_line_size_cfg(), _default_char_size_cfg())
        for row in range(table.rowCount()):
            for column in (2, 3):
                table.item(row, column).setText('')
        refresh()

    def reroll(layer):
        _typography_reroll(panel, layer)
        preview_seed[0] = random.getrandbits(32)
        refresh()

    def save():
        lines, chars = values()
        selected = {str(index): limits for row, (index, _) in enumerate(visible_lines)
                    if (limits := selected_range(row)) is not None}
        track_update = (track_keys, selected) if track_keys and visible_lines else None
        if not _save_ui_settings(panel, '排版设置', {'line_size': lines, 'char_size': chars},
                                 dialog=dlg, typography_tracks=track_update):
            return
        _typography_apply_now(panel, 'typography-save')
        dlg.accept()

    populate(line_cfg, char_cfg)
    for item in (line_on, char_on, avoid):
        item.toggled.connect(_safe_slot(refresh))
    for item in (line_mode, distribution, scope, char_mode):
        item.currentIndexChanged.connect(_safe_slot(refresh))
    for item in (line_lo, line_hi, line_delta, char_lo, char_hi, char_delta):
        item.valueChanged.connect(_safe_slot(refresh))
    table.itemChanged.connect(_safe_slot(refresh))
    table.currentCellChanged.connect(_safe_slot(refresh))
    sample.textChanged.connect(_safe_slot(refresh))
    line_reroll.clicked.connect(_safe_slot(lambda: reroll(0)))
    char_reroll.clicked.connect(_safe_slot(lambda: reroll(1)))
    buttons = w.QHBoxLayout()
    defaults, cancel, apply = (w.QPushButton(label) for label in ('恢复默认', '取消', '保存并应用'))
    apply.setObjectName('extTypographyApply')
    apply.setAutoDefault(False)
    defaults.clicked.connect(_safe_slot(reset))
    cancel.clicked.connect(dlg.reject)
    apply.clicked.connect(_safe_slot(save))
    buttons.addWidget(defaults)
    buttons.addStretch()
    buttons.addWidget(cancel)
    buttons.addWidget(apply)
    root.addLayout(buttons)
    tabs.setCurrentIndex(1 if initial_tab == 1 else 0)
    refresh()
    return dlg.exec_()


# limbus-exit-render-smoothness-v1
# limbus-exit-render-smoothness-v2
_EXT_GLYPH_METRICS_LOCK = threading.Lock()
_EXT_GLYPH_METRICS_CACHE = OrderedDict()
_EXT_FONT_HEIGHT_CACHE = OrderedDict()


def _ext_text_metrics(font, text, g=None):
    g = _G if g is None else g
    font_key = font.toString()
    chars = dict.fromkeys(text)
    values = {}
    with _EXT_GLYPH_METRICS_LOCK:
        height = _EXT_FONT_HEIGHT_CACHE.get(font_key)
        if height is not None:
            _EXT_FONT_HEIGHT_CACHE.move_to_end(font_key)
        for ch in chars:
            key = font_key, ch
            value = _EXT_GLYPH_METRICS_CACHE.get(key)
            if value is not None:
                values[ch] = value
                _EXT_GLYPH_METRICS_CACHE.move_to_end(key)
    missing = chars.keys() - values.keys()
    if height is None or missing:
        # Qt can hold a platform font lock here. Cache hits on other threads
        # must never wait for a miss to finish measuring glyphs.
        metrics = g['QFontMetrics'](font)
        height = float(metrics.height()) if height is None else height
        for ch in missing:
            rect = metrics.boundingRect(ch)
            values[ch] = (float(metrics.horizontalAdvance(ch)),
                          (float(rect.left()), float(rect.top()), float(rect.width()), float(rect.height())))
        with _EXT_GLYPH_METRICS_LOCK:
            _EXT_FONT_HEIGHT_CACHE[font_key] = height
            _EXT_FONT_HEIGHT_CACHE.move_to_end(font_key)
            if len(_EXT_FONT_HEIGHT_CACHE) > 256:
                _EXT_FONT_HEIGHT_CACHE.popitem(last=False)
            for ch in missing:
                key = font_key, ch
                _EXT_GLYPH_METRICS_CACHE[key] = values[ch]
                _EXT_GLYPH_METRICS_CACHE.move_to_end(key)
                if len(_EXT_GLYPH_METRICS_CACHE) > 16384:
                    _EXT_GLYPH_METRICS_CACHE.popitem(last=False)
    rect_type = g['QRectF']
    return height, [values[ch][0] for ch in text], [rect_type(*values[ch][1]) for ch in text]


def _ext_font_height(font, g=None):
    return _ext_text_metrics(font, '', g)[0]


def _bilingual_wrap_extra(length, height, screen_width):
    """Use the same lane pitch as src137's device-space staggered wrap."""
    if screen_width <= 1 or length <= screen_width or height <= 0:
        return 0.0
    return (math.ceil(length / screen_width) - 1) * max(height * 1.15, height + 8.0)


def _patch_bilingual_dedup(module_globals):
    g = module_globals

    def rebind_on_init(init):
        @functools.wraps(init)
        def initialize(self, *args, **kwargs):
            # Frozen H95F5b replaces both lookups and the aligner after install().
            # Recheck before the first use, including calls inside the constructor.
            _patch_bilingual_dedup(g)
            return init(self, *args, **kwargs)
        return initialize

    for name in ('LyricWindow', 'ControlPanel'):
        cls = g.get(name)
        # Other extension layers also wrap __init__. Mark the class, not the outermost function.
        if isinstance(cls, type) and not vars(cls).get('_ext_bilingual_init_patched'):
            cls.__init__ = rebind_on_init(cls.__init__)
            cls._ext_bilingual_init_patched = True

    # Guard the legacy painters independently of the replaceable lookup functions.
    active = g.get('_h95f6_draw_active_translation')
    if callable(active) and getattr(active, '_ext_bilingual_dedup', False) is not True:
        @functools.wraps(active)
        def draw_active(window, *args, **kwargs):
            if getattr(window, '_h95f10f9_suppress_legacy_translation', False):
                return False
            return active(window, *args, **kwargs)

        draw_active._ext_bilingual_dedup = True
        g['_h95f6_draw_active_translation'] = draw_active

    secondary = g.get('_h95f5_draw_secondary_text')
    if callable(secondary) and getattr(secondary, '_ext_bilingual_dedup', False) is not True:
        @functools.wraps(secondary)
        def draw_secondary(painter, *args, **kwargs):
            device = getattr(painter, 'device', None)
            if callable(device) and getattr(device(), '_h95f10f9_suppress_legacy_translation', False):
                return False
            return secondary(painter, *args, **kwargs)

        draw_secondary._ext_bilingual_dedup = True
        g['_h95f5_draw_secondary_text'] = draw_secondary

    def guarded_lookup(original):
        @functools.wraps(original)
        def lookup(window, index=None):
            if getattr(window, '_h95f10f9_suppress_legacy_translation', False):
                return ''
            trans = original(window, index)
            if not trans or getattr(window, '_h95f5_bilingual_mode', 'bilingual') != 'bilingual':
                return trans
            try:
                current = getattr(window, 'displayed_line_index', -1)
                idx = int(current if index is None else index)
                lines = (getattr(window, '_h95_unified_track', None) or {}).get('lines') or []
                if 0 <= idx < len(lines):
                    main = lines[idx].get('text')
                elif index is None or idx == current:
                    main = getattr(window, 'full_text', '')
                else:
                    return trans
                if _bilingual_duplicate(str(main or ''), str(trans)):
                    return ''
            except (AttributeError, TypeError, ValueError, IndexError):
                pass
            return trans

        lookup._ext_bilingual_dedup = True
        return lookup

    # The mature active paint path also calls the saved lookup directly.
    for name in ('_h95f5_translation_for_line', '_H95F10F9_TRANSLATION_LOOKUP_PRE'):
        original = g.get(name)
        if callable(original) and getattr(original, '_ext_bilingual_dedup', False) is not True:
            g[name] = guarded_lookup(original)

    align = g.get('_h95f5_align_translation_lines')
    if callable(align) and getattr(align, '_ext_bilingual_dedup', False) is not True:
        @functools.wraps(align)
        def align_lines(main_lines, translation_timeline, *args, **kwargs):
            lines = list(main_lines or ())
            result = list(align(lines, translation_timeline, *args, **kwargs))
            previous_ms, previous_norm = None, ''
            for i, (line, trans) in enumerate(zip(lines, result)):
                try:
                    at = int(line['start_ms'])
                except (KeyError, TypeError, ValueError, OverflowError):
                    at = None
                norm = _bilingual_dedup_norm(str(trans or ''))
                repeated = (norm and norm == previous_norm and at is not None
                            and previous_ms is not None and abs(at - previous_ms) <= 150)
                if repeated or (trans and isinstance(line, dict)
                                and _bilingual_duplicate(str(line.get('text') or ''), str(trans))):
                    result[i] = ''
                previous_ms, previous_norm = at, norm
            return result

        align_lines._ext_bilingual_dedup = True
        g['_h95f5_align_translation_lines'] = align_lines

    layout = g.get('_h95f10f4_translation_layout')
    if callable(layout) and getattr(layout, '_ext_bilingual_dedup', False) is not True:
        @functools.wraps(layout)
        def translation_layout(owner, text, history=False):
            if owner is not None and not history:
                # F10 reads the active plan before its layout cache. Invalidate
                # both before either fast path can reuse a previous baseline.
                geometry = (round(float(getattr(owner, 'angle', 0.0) or 0.0), 3),
                            str(getattr(owner, 'full_text', '') or ''),
                            round(float(getattr(owner, 'spacing', 5.0) or 5.0), 3),
                            bool(getattr(owner, 'horizontal_wrap', False)))
                if geometry != getattr(owner, '_ext_bilingual_geom_key', None):
                    owner._h95f10f10_translation_layout_cache = None
                    plan = getattr(owner, '_h95f10f10_render_plan', None)
                    if isinstance(plan, dict):
                        plan['translation_layout'] = None
                    owner._ext_bilingual_geom_key = geometry
            base = layout(owner, text, history)
            if not base or not getattr(owner, 'horizontal_wrap', False):
                return base
            try:
                main = getattr(owner, 'text' if history else 'full_text', '')
                screen_width = getattr(owner, 'screen_width', 0) or owner.width()
                if not main or screen_width <= 1:
                    return base
                spacing = float(getattr(owner, 'spacing', 5.0) or 5.0)
                measure = getattr(owner, '_placement_metrics', None)
                if callable(measure):
                    length, height, _ = measure(main, owner.font, spacing)
                else:
                    advances = getattr(owner, '_glyph_cache_advances', ())
                    height = getattr(owner, '_glyph_cache_height', 0)
                    if not height or len(advances) != len(main):
                        fm = g['QFontMetrics'](owner.font)
                        height = fm.height()
                        advances = [fm.horizontalAdvance(ch) for ch in main]
                    length = sum(advances) + (len(main) - 1) * spacing
                extra = _bilingual_wrap_extra(length * abs(base[3]), height, screen_width)
                if extra:
                    # Never mutate the host's cached tuple or invalidate its style key.
                    return base[:2] + (base[2] + extra,) + base[3:]
            except (AttributeError, KeyError, IndexError, TypeError, ValueError, RuntimeError):
                pass
            return base

        translation_layout._ext_bilingual_dedup = True
        g['_h95f10f4_translation_layout'] = translation_layout


def _ext_exit_worker_below_normal():
    if os.name != 'nt':
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentThread.argtypes = ()
        kernel.GetCurrentThread.restype = wintypes.HANDLE
        kernel.SetThreadPriority.argtypes = (wintypes.HANDLE, ctypes.c_int)
        kernel.SetThreadPriority.restype = wintypes.BOOL
        kernel.SetThreadPriority(kernel.GetCurrentThread(), -1)
    except Exception:
        pass


def _patch_exit_render_smoothness(module_globals):
    import queue

    g = module_globals
    if g.get('_limbus_exit_smooth_patched'):
        return
    window_type, row_type = g.get('LyricWindow'), g.get('FadingLine')
    required = ('QFont', 'QRectF', 'QPointF', 'QPixmap', 'QPainter', 'Qt')
    if not all(name in g for name in (*required, 'QFontMetrics')):
        return
    QFont, QRectF, QPointF, QPixmap, QPainter, Qt = (g[name] for name in required)
    g['_limbus_exit_smooth_patched'] = True
    g['_GLYPH_METRICS_CACHE'] = _EXT_GLYPH_METRICS_CACHE
    g['_FONT_HEIGHT_CACHE'] = _EXT_FONT_HEIGHT_CACHE
    for name, minimum in (
        ('HIRES_GLYPH_SPRITE_CACHE_MAX_PIXELS', 48000000),
        ('HIRES_GLYPH_SPRITE_CACHE_MAX_ENTRIES', 4096),
        ('SONG_FRAGMENT_ATLAS_MAX_PIXELS', 18000000),
        ('SONG_FRAGMENT_ATLAS_MAX_EDGE', 6144),
        ('SONG_FRAGMENT_ATLAS_CACHE_MAX_PIXELS', 36000000),
        # Allow for the worker's cooperative pauses while a long exit is visible.
        ('SONG_FRAGMENT_ATLAS_BUILD_BUDGET_MS', 5000.0),
    ):
        g[name] = max(g.get(name) or 0, minimum)

    def remember(cache, key, value, limit):
        cache[key] = value
        cache.move_to_end(key)
        if len(cache) > limit:
            cache.popitem(last=False)
        return value

    def row_metrics(owner, text, prefix):
        font = owner.font
        key = f'{font.toString()}|{text}'
        if (getattr(owner, prefix + 'key', None) == key
                and all(len(getattr(owner, prefix + field, ())) == len(text)
                        for field in ('advances', 'bounds', 'paths'))):
            return False
        height, advances, bounds = _ext_text_metrics(font, text, g)
        for field, value in (('key', key), ('height', height), ('advances', advances),
                             ('bounds', bounds), ('paths', [None] * len(text)), ('elements', 0)):
            setattr(owner, prefix + field, value)
        return True

    active_metrics_pre = getattr(window_type, '_ensure_active_glyph_cache', None)
    if callable(active_metrics_pre):
        @functools.wraps(active_metrics_pre)
        def ensure_active_metrics(window, require_paths=True):
            if g.get('HIRES_GLYPH_SPRITE_ENABLED', True):
                try:
                    row_metrics(window, window.full_text, '_active_glyph_cache_')
                    return
                except Exception:
                    require_paths = False
            return active_metrics_pre(window, require_paths=require_paths)

        window_type._ensure_active_glyph_cache = ensure_active_metrics

    row_metrics_pre = getattr(row_type, 'refresh_visual_cache', None)
    if callable(row_metrics_pre):
        @functools.wraps(row_metrics_pre)
        def refresh_row_metrics(row):
            if not g.get('HIRES_GLYPH_SPRITE_ENABLED', True):
                if any(path is None for path in getattr(row, '_glyph_cache_paths', ())):
                    row._glyph_cache_key = None
                return row_metrics_pre(row)
            try:
                if not row_metrics(row, row.text, '_glyph_cache_'):
                    return
                row._composite_cache_dirty = True
                row._row_sprite_dirty = True
                row._row_sprite_pixmap = None
                row._row_sprite_pixels = 0
                row._row_fragment_sheet_pixmap = None
                row._row_fragment_meta = []
                row._row_fragment_pixels = 0
                row._row_fragment_sheet_dirty = True
                if getattr(row, '_shared_fragment_atlas', None) is getattr(row, '_limbus_owned_shared_atlas', None):
                    row._shared_fragment_atlas = None
                row._limbus_owned_shared_atlas = None
                row._row_fragment_batch_broken = False
                row._row_fragment_failure_reason = ''
                row._last_fragment_local_bounds = QRectF()
                row._r25_fragment_plan_key = row._r25_fragment_plan = None
            except Exception:
                row._glyph_cache_key = None

        row_type.refresh_visual_cache = refresh_row_metrics

    schedule_pre = getattr(window_type, '_schedule_song_fragment_atlas', None)
    if callable(schedule_pre):
        @functools.wraps(schedule_pre)
        def schedule_song_atlas(window, visual_style=None, prewarm_only=False):
            return _typography_schedule_atlas(schedule_pre, window, visual_style, prewarm_only, QFont)

        window_type._schedule_song_fragment_atlas = schedule_song_atlas

    shared_atlas_pre = getattr(window_type, '_shared_song_fragment_atlas', None)
    if callable(shared_atlas_pre) and callable(getattr(window_type, '_activate_cached_song_fragment_atlas', None)):
        @functools.wraps(shared_atlas_pre)
        def shared_song_atlas(window):
            shared = shared_atlas_pre(window)
            if shared is not None:
                return shared
            cache = getattr(window, '_song_fragment_atlas_cache', None)
            if not cache or not callable(getattr(window, '_current_fragment_style_signature', None)):
                return None
            try:
                sig = window._current_fragment_style_signature()
                desired = getattr(window, '_song_fragment_atlas_desired_key', None)
                candidate = desired if (desired in cache and desired[0] == sig) else None
                if candidate is None:
                    for key in reversed(tuple(cache.keys())):
                        if isinstance(key, tuple) and key and key[0] == sig:
                            candidate = key
                            break
                if candidate is not None and window._activate_cached_song_fragment_atlas(candidate):
                    return shared_atlas_pre(window)
            except Exception:
                pass
            return None

        window_type._shared_song_fragment_atlas = shared_song_atlas

    placement_pre = getattr(window_type, '_placement_metrics', None)
    if callable(placement_pre):
        @functools.wraps(placement_pre)
        def placement_metrics(window, text, font=None, spacing=None):
            text = str(text or '')
            font = font or window.font
            spacing = float(window.spacing if spacing is None else spacing)
            cache = getattr(window, '_placement_metric_cache', None)
            if not isinstance(cache, dict):
                cache = window._placement_metric_cache = {}
            key = (font.toString(), text, round(spacing, 4),
                   round(float(window.glow_size), 3), round(float(window.stroke_width), 3))
            value = cache.get(key)
            if value is None:
                height, advances, _bounds = _ext_text_metrics(font, text + '字', g)
                length = sum(advances[:-1]) + spacing * max(0, len(text) - 1)
                pad = max(18.0, height * 0.70 + float(window.glow_size) + float(window.stroke_width) * 2.0)
                value = cache[key] = (max(advances[-1], length), height, pad)
                if len(cache) > 96:
                    for stale in list(cache)[:32]:
                        if stale != key:
                            cache.pop(stale, None)
            return value

        window_type._placement_metrics = placement_metrics

    obstacles_pre = g.get('_H95F5_OBSTACLES_PRE') or getattr(window_type, '_placement_obstacles', None)
    if callable(obstacles_pre):
        preserve_h68 = obstacles_pre is g.get('_h68_placement_obstacles')
        preserve_h53 = getattr(obstacles_pre, '_limbus_layer', '') == 'H53'

        @functools.wraps(obstacles_pre)
        def placement_obstacles(window):
            obstacles = []
            for fading, attr in ((False, 'history_lines'), (True, 'fading_lines')):
                for row in list(getattr(window, attr, ()) or ()):
                    try:
                        alpha = float(getattr(row, 'alpha', 255) or 0) if fading else 255.0
                        weight = max(0.25, min(1.0, alpha / 255.0)) if fading else 1.0
                        if preserve_h68 and g['_h66_is_blur_decay_row'](row):
                            weight = g['_h68_blur_readability'](row, fading)
                            if fading and weight <= float(g['H68_BLUR_EXIT_WEIGHT_FLOOR']) + 0.005:
                                continue
                            alpha = 255.0 * weight if fading else alpha
                        elif fading and alpha < 55:
                            continue
                        box = window._placement_box(row.text, row.x, row.y, row.angle, row.font, row.spacing)
                        max_scale = max([1.0] + [float(scale or 1.0) for scale in getattr(row, 'glyph_scales', ()) or ()])
                        height = float(getattr(row, '_glyph_cache_height', 0.0) or _ext_font_height(row.font, g))
                        growth = min(110.0, max(0.0, height * (max_scale - 1.0) * 0.62))
                        shake = min(24.0, max(0.0, float(getattr(row, 'shake_intensity', 0) or 0) * 2.0))
                        box = window._placement_expand_box(box, growth + shake)
                        if fading:
                            box = window._placement_swept_fade_box(
                                box, alpha, getattr(row, 'fade_speed', 0), getattr(row, 'rise_speed', 0))
                        obstacles.append((box, float(row.angle), weight, 'fading-sweep' if fading else 'history'))
                    except Exception:
                        pass
            if preserve_h53 and getattr(window, '_h53_center_block_active', False):
                obstacles.append((g['_h53_center_box'](window), 0.0,
                                  float(g['H53_CENTER_OBSTACLE_WEIGHT']), 'h53-center-zone'))
            return obstacles

        if callable(g.get('_H95F5_OBSTACLES_PRE')):
            g['_H95F5_OBSTACLES_PRE'] = placement_obstacles
        else:
            window_type._placement_obstacles = placement_obstacles

    region_pre = g.get('_H95F7_ACTIVE_REGION_PRE') or getattr(window_type, '_active_visual_region', None)
    if callable(region_pre) and all(callable(g.get(name)) for name in (
            'QRegion', 'QTransform', '_audio_emphasis_cursor_offsets')):
        @functools.wraps(region_pre)
        def active_visual_region(window):
            try:
                text = window.full_text
                if not text or int(window.char_index or 0) <= 0:
                    return g['QRegion']()
                advances = getattr(window, '_active_glyph_cache_advances', ())
                height = getattr(window, '_active_glyph_cache_height', 0.0)
                if not height or len(advances) != len(text):
                    height, advances, _bounds = _ext_text_metrics(window.font, text, g)
                scales = getattr(window, '_audio_emphasis_latched_scales', ()) or ()
                offsets = g['_audio_emphasis_cursor_offsets'](advances, scales, window.spacing)
                visible = max(1, min(len(text), int(window.char_index)))
                end = visible - 1
                total = float(offsets[end] + advances[end]) if offsets else sum(advances[:visible])
                start = float(offsets[0]) if offsets else 0.0
                angle = math.radians(float(window.angle or 0.0))
                cos_angle, sin_angle = math.cos(angle), math.sin(angle)
                x0, y0, x1, y1 = start * cos_angle, start * sin_angle, total * cos_angle, total * sin_angle
                lh = max(24.0, float(height))
                try:
                    limit = float(g['AUDIO_EMPHASIS_ABSOLUTE_MAX_SCALE'])
                    actual_scale = max((max(1.0, min(limit, float(scale))) for scale in scales[:visible]), default=1.0)
                except (KeyError, TypeError, ValueError):
                    actual_scale = 1.0
                pad = max(42.0, lh * actual_scale * 1.35 + float(window.glow_size or 0.0))
                local = QRectF(min(x0, x1) - pad, min(y0, y1) - lh - pad,
                               abs(x1 - x0) + lh + 2.0 * pad, abs(y1 - y0) + 3.0 * lh + 2.0 * pad)
                transform = window.persp_transform if window.perspective_enabled else g['QTransform']()
                return window._map_visual_local_rect(local, transform, window.x, window.y,
                                                     bool(window.horizontal_wrap), lh)
            except Exception:
                return g['QRegion']()

        if callable(g.get('_H95F7_ACTIVE_REGION_PRE')):
            g['_H95F7_ACTIVE_REGION_PRE'] = active_visual_region
        else:
            window_type._active_visual_region = active_visual_region

    def row_style(row):
        return (row.font, row.color, row.stroke_color, row.stroke_width, row.outline_enabled,
                row.shadow_enabled, row.shadow_color, row.glow, row.glow_color, row.glow_size, row.glow_alpha)

    def fragment_meta(raw):
        rect, left, top, width, height = raw[:5]
        return QRectF(rect), float(left), float(top), float(width), float(height), float(raw[5] if len(raw) >= 6 else 1)

    def row_chars(row):
        return tuple(dict.fromkeys(ch for ch in row.text if not ch.isspace()))

    def sprite_key(signature, ch):
        return (signature[0], ch, *signature[1:])

    def sprite_sheet_enabled():
        return (g.get('HIRES_GLYPH_SPRITE_ENABLED', True) and g.get('ROW_FRAGMENT_HIRES_ENABLED', True)
                and g.get('ROW_FRAGMENT_BATCH_ENABLED', True) and callable(g.get('_fragment_style_signature'))
                and g.get('_HIRES_GLYPH_SPRITE_CACHE') is not None)

    def shared_complete(shared, signature, chars):
        return bool(shared and shared[0] is not None and not shared[0].isNull()
                    and shared[2] == signature and all(ch in shared[1] for ch in chars))

    def restore_shared_sheet(window, row, signature, chars):
        shared = getattr(row, '_shared_fragment_atlas', None)
        if shared_complete(shared, signature, chars):
            return shared
        cache = getattr(window, '_song_fragment_atlas_cache', None)
        if cache is None:
            return None
        for key, entry in reversed(tuple(cache.items())):
            if key[0] != signature:
                continue
            sheet, cmap, pixels = entry[:3]
            candidate = (sheet, cmap, signature, pixels)
            if shared_complete(candidate, signature, chars):
                if hasattr(cache, 'move_to_end'):
                    cache.move_to_end(key)
                row._shared_fragment_atlas = candidate
                return candidate
        return None

    def queue_exit_glyphs(row, signature, missing):
        ref = getattr(row, '_limbus_exit_window_ref', None)
        window = ref() if ref is not None else None
        enqueue = g.get('_h95f10f9_enqueue_missing')
        if window is None or not callable(enqueue) or not missing:
            return
        now = time.monotonic()
        if now < getattr(row, '_limbus_exit_prewarm_after', 0.0):
            return
        row._limbus_exit_prewarm_after = now + 0.08
        # The native queue supersedes requests by (window, lane). Keep one
        # exit batch alive until the worker and its GUI handoff finish.
        previous = getattr(window, '_limbus_exit_warm_keys', ())
        pending = g.get('_H95F10F9_GLYPH_PENDING')
        lock = g.get('_H95F10F9_PREWARM_LOCK')
        if lock is not None and pending is not None:
            with lock:
                is_pending = any(key in pending for key in previous)
                missing = tuple(ch for ch in missing if sprite_key(signature, ch) not in pending)
            if is_pending:
                window._limbus_exit_warm_grace = now + 0.10
                return
        cache = g.get('_HIRES_GLYPH_SPRITE_CACHE') or {}
        in_transit = bool(previous) and any(key not in cache for key in previous)
        if not missing or (in_transit and now < getattr(window, '_limbus_exit_warm_grace', 0.0)):
            return
        # The native retry limiter must run before it reserves glyph keys.
        recent = (getattr(window, '_h95f10f9_prewarm_recent', None) or {}).get('exit-row')
        if recent and (signature, missing) == recent[0] and now * 1000.0 < recent[1]:
            return
        if enqueue(window, signature, missing, lane='exit-row', priority=-1):
            window._limbus_exit_warm_keys = tuple(sprite_key(signature, ch) for ch in missing)
            window._limbus_exit_warm_grace = now + 0.12

    sheet_pre = getattr(row_type, '_ensure_row_fragment_sheet', None)
    if callable(sheet_pre):
        @functools.wraps(sheet_pre)
        def ensure_row_fragment_sheet(row):
            if not sprite_sheet_enabled():
                row._limbus_exit_cold_pending = False
                return sheet_pre(row)
            if not row.text:
                row._limbus_exit_cold_pending = False
                return None
            signature = g['_fragment_style_signature'](*row_style(row))
            chars = row_chars(row)
            shared = getattr(row, '_shared_fragment_atlas', None)
            if shared_complete(shared, signature, chars):
                sheet, cmap, _, pixels = shared
                meta = [None if ch.isspace() else fragment_meta(cmap[ch]) for ch in row.text]
                row._limbus_exit_cold_pending = False
                return sheet, meta, int(pixels or 0)
            sheet = row._row_fragment_sheet_pixmap
            meta = row._row_fragment_meta
            if (sheet is not None and not row._row_fragment_sheet_dirty
                    and len(meta) == len(row.text) and (not sheet.isNull() or row._row_fragment_pixels == 0)):
                row._limbus_exit_cold_pending = False
                return sheet, list(meta), int(row._row_fragment_pixels or 0)
            row._limbus_exit_cold_pending = True
            row._row_fragment_sheet_dirty = True
            if not signature:
                return None
            cache = g['_HIRES_GLYPH_SPRITE_CACHE']
            entries, missing = {}, []
            for ch in chars:
                key = sprite_key(signature, ch)
                sprite = cache.get(key)
                if sprite is None or sprite[0].isNull():
                    missing.append(ch)
                else:
                    cache.move_to_end(key)
                    entries[ch] = sprite
            if missing:
                queue_exit_glyphs(row, signature, tuple(missing))
                return None
            limit_key = (signature, row.text)
            if limit_key == getattr(row, '_limbus_exit_sheet_limit', None):
                return None
            try:
                row.refresh_visual_cache()
                sheet, by_char, pixels = QPixmap(), {}, 0
                if entries:
                    area = sum((entry[0].width() + 4) * (entry[0].height() + 4) for entry in entries.values())
                    widest = max(entry[0].width() + 4 for entry in entries.values())
                    target_w = max(widest, min(4096, max(512, math.ceil(math.sqrt(area) * 1.35))))
                    x = y = used_w = 2
                    shelf_h = 0
                    for ch, (glyph, left, top, lw, lh, _) in entries.items():
                        iw, ih = glyph.width(), glyph.height()
                        if x + iw + 2 > target_w and x > 2:
                            x, y, shelf_h = 2, y + shelf_h + 4, 0
                        by_char[ch] = (QRectF(x, y, iw, ih), float(left), float(top),
                                       max(1.0, float(lw)), max(1.0, float(lh)),
                                       float(g.get('HIRES_GLYPH_SPRITE_SUPERSAMPLE', 2)))
                        x += iw + 4
                        shelf_h, used_w = max(shelf_h, ih), max(used_w, x)
                    used_w, used_h = min(target_w, used_w), y + shelf_h + 2
                    pixels = used_w * used_h
                    edge_limit = int(g.get('ROW_FRAGMENT_SHEET_MAX_EDGE', 4096))
                    if max(used_w, used_h) > edge_limit or pixels > int(g.get('ROW_FRAGMENT_SHEET_MAX_PIXELS', 6000000)):
                        row._limbus_exit_sheet_limit = limit_key
                        return None
                    sheet = QPixmap(used_w, used_h)
                    if sheet.isNull():
                        row._limbus_exit_sheet_limit = limit_key
                        return None
                    sheet.fill(Qt.transparent)
                    qp = QPainter(sheet)
                    try:
                        for ch, (glyph, *_rest) in entries.items():
                            qp.drawPixmap(by_char[ch][0], glyph, QRectF(0.0, 0.0, glyph.width(), glyph.height()))
                    finally:
                        qp.end()
                row._row_fragment_sheet_pixmap = sheet
                row._row_fragment_meta = [by_char.get(ch) for ch in row.text]
                row._row_fragment_pixels = pixels
                row._row_fragment_sheet_dirty = False
                row._limbus_exit_cold_pending = False
                if entries:
                    row._row_fragment_build_count = int(getattr(row, '_row_fragment_build_count', 0) or 0) + 1
                    owned_shared = (sheet, by_char, signature, pixels)
                    row._limbus_owned_shared_atlas = owned_shared
                    if not shared_complete(getattr(row, '_shared_fragment_atlas', None), signature, chars):
                        row._shared_fragment_atlas = owned_shared
                return sheet, row._row_fragment_meta, pixels
            except Exception:
                row._limbus_exit_sheet_limit = limit_key
                return None

        row_type._ensure_row_fragment_sheet = ensure_row_fragment_sheet

    material_pre = g.get('_h95f10f17_history_material_ready')
    if callable(material_pre):
        @functools.wraps(material_pre)
        def history_material_ready(row):
            if material_pre(row):
                return True
            if not sprite_sheet_enabled():
                return False
            try:
                if getattr(row, '_limbus_exit_window_ref', None) is not None and transition_ready:
                    return True
                signature = g['_fragment_style_signature'](*row_style(row))
                cache = g['_HIRES_GLYPH_SPRITE_CACHE']
                chars = row_chars(row)
                return bool(signature and chars and all(sprite_key(signature, ch) in cache for ch in chars))
            except Exception:
                return False

        g['_h95f10f17_history_material_ready'] = history_material_ready

    QTransform = g.get('QTransform')

    class WrapCoordinates:
        def __init__(self, row):
            self.window_ref = getattr(row, '_limbus_exit_window_ref', None)
            x, y = float(row.x), float(row.y)
            transform = getattr(row, 'persp_transform', None)
            perspective = QTransform(transform) if transform is not None else QTransform()
            self.key = (round(x, 1), round(y, 1), tuple(round(value, 5) for value in (
                perspective.m11(), perspective.m12(), perspective.m13(),
                perspective.m21(), perspective.m22(), perspective.m23(),
                perspective.m31(), perspective.m32(), perspective.m33(),
            )))
            perspective.translate(x, y)
            self.matrix = perspective

        def transform(self):
            return self.matrix

    draw_pre = getattr(row_type, '_draw_row_fragments', None)
    wrap_adjust = g.get('_device_space_staggered_wrap_adjust')
    emphasis_offsets = g.get('_audio_emphasis_cursor_offsets')
    transition_ready = callable(draw_pre) and all(callable(fn) for fn in (QTransform, wrap_adjust, emphasis_offsets))

    def wrap_context(row, painter):
        screen_width = int(row.screen_width or 0)
        if not row.horizontal_wrap or screen_width <= 1:
            return None, screen_width, 0
        wrap = getattr(row, '_limbus_exit_wrap_coordinates', None)
        if wrap is None:
            wrap = row._limbus_exit_wrap_coordinates = WrapCoordinates(row)
        return wrap, screen_width, int(painter.viewport().height())

    def glyph_origin(row, i, ox, oy, height, wrap, sw, vh):
        if wrap is not None:
            br = row._glyph_cache_bounds[i]
            width = float(row._glyph_cache_advances[i])
            rect = QRectF(ox + br.left(), oy + height / 3.0 + br.top(),
                          max(width, br.width(), 1.0), max(br.height(), 1.0))
            dx, dy, _cycle = wrap_adjust(wrap, rect, sw, vh, height)
            return ox + dx, oy + dy
        return ox, oy

    def glyph_scale(row, i):
        scale = float(row.glyph_scales[i]) if i < len(row.glyph_scales) else 1.0
        return max(1.0, min(float(g.get('AUDIO_EMPHASIS_ABSOLUTE_MAX_SCALE', 1.0)), scale))

    def padded_fragment_bounds(row, bounds):
        if bounds.isEmpty():
            return bounds
        pad = max(12.0, abs(float(row.shake_intensity or 0.0)) * 3.0 + 6.0)
        return bounds.adjusted(-pad, -pad, pad, pad)

    def draw_pending_fragments(row, painter):
        row.refresh_visual_cache()
        th = float(row._glyph_cache_height)
        advances = row._glyph_cache_advances
        offsets = emphasis_offsets(advances, row.glyph_scales, row.spacing)
        wrap, sw, vh = wrap_context(row, painter)
        angle = math.radians(row.angle)
        cos_angle, sin_angle = math.cos(angle), math.sin(angle)
        signature = g['_fragment_style_signature'](*row_style(row))
        cache = g['_HIRES_GLYPH_SPRITE_CACHE']
        shakes = row.char_shakes if g.get('LIVE_HISTORY_DRAW_ENABLED', True) else ()
        bounds = QRectF()
        painter.save()
        try:
            painter.setOpacity(max(0.0, min(1.0, float(row.alpha) / 255.0)))
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
            painter.setFont(row.font)
            painter.setPen(row.color)
            for i, ch in enumerate(row.text):
                if ch.isspace():
                    continue
                cursor = float(offsets[i])
                ox, oy = glyph_origin(row, i, cursor * cos_angle, cursor * sin_angle, th, wrap, sw, vh)
                if i < len(shakes):
                    ox += float(shakes[i].get('x', 0) or 0)
                    oy += float(shakes[i].get('y', 0) or 0)
                scale = glyph_scale(row, i)
                key = sprite_key(signature, ch) if signature else None
                sprite = cache.get(key)
                if sprite is not None and not sprite[0].isNull():
                    cache.move_to_end(key)
                    pixmap, left, top, lw, lh, _pixels = sprite
                    x, y = ox + left, oy + top
                else:
                    br = row._glyph_cache_bounds[i]
                    x, y = ox + br.left(), oy + th / 3.0 + br.top()
                    lw, lh = br.width(), br.height()
                    pixmap = None
                cx, cy = x + lw * 0.5, y + lh * 0.82
                bounds = bounds.united(QRectF(cx + (x - cx) * scale, cy + (y - cy) * scale, lw * scale, lh * scale))
                if scale > 1.001:
                    painter.save()
                    painter.translate(cx, cy)
                    painter.scale(scale, scale)
                    painter.translate(-cx, -cy)
                try:
                    if pixmap is not None:
                        painter.drawPixmap(QPointF(x, y), pixmap)
                    else:
                        painter.drawText(QPointF(ox, oy + th / 3.0), ch)
                finally:
                    if scale > 1.001:
                        painter.restore()
        finally:
            painter.restore()
            row._last_fragment_local_bounds = padded_fragment_bounds(row, bounds)
        return True

    if transition_ready:
        @functools.wraps(draw_pre)
        def draw_row_fragments(row, painter):
            pack = row._ensure_row_fragment_sheet()
            if pack is None:
                if getattr(row, '_limbus_exit_cold_pending', False):
                    try:
                        return draw_pending_fragments(row, painter)
                    except Exception:
                        return True
                return False
            sheet, meta, _pixels = pack
            if sheet is None or sheet.isNull():
                row._last_fragment_local_bounds = QRectF()
                return True
            try:
                wrap, screen_width, viewport_h = wrap_context(row, painter)
                guard_key = globals().get('_screen_guard_wrap_plan_key')
                if (not row._glyph_cache_height or len(row._glyph_cache_advances) != len(row.text)
                        or len(row._glyph_cache_bounds) != len(row.text)):
                    row.refresh_visual_cache()
                plan_key = (
                    int(sheet.cacheKey()), str(row._glyph_cache_key or ''), str(row.text or ''),
                    round(float(row.spacing or 0.0), 4), round(float(row.angle or 0.0), 4),
                    bool(row.horizontal_wrap), screen_width, viewport_h,
                    tuple(round(float(scale), 4) for scale in row.glyph_scales or ()),
                    wrap.key if wrap is not None else None,
                    guard_key(wrap) if wrap is not None and callable(guard_key) else None, len(meta),
                )
                cached = row._r25_fragment_plan if row._r25_fragment_plan_key == plan_key else None
                if cached is None:
                    th = row._glyph_cache_height
                    angle = math.radians(row.angle)
                    cos_angle, sin_angle = math.cos(angle), math.sin(angle)
                    advances = row._glyph_cache_advances
                    offsets = emphasis_offsets(advances, row.glyph_scales, row.spacing)
                    static = []
                    bounds = QRectF()
                    for i, item in enumerate(meta):
                        if item is None:
                            static.append(None)
                            continue
                        source, left, top, lw, lh, source_ss = fragment_meta(item)
                        cursor = float(offsets[i]) if i < len(offsets) else 0.0
                        ox, oy = glyph_origin(row, i, cursor * cos_angle, cursor * sin_angle, th,
                                              wrap, screen_width, viewport_h)
                        scale = glyph_scale(row, i)
                        static.append((source, ox + left + lw * 0.5, oy + top + lh * (0.82 - 0.32 * scale),
                                       scale / max(1.0, source_ss)))
                        rect = QRectF(ox + left + lw * 0.5 * (1.0 - scale),
                                      oy + top + lh * 0.82 * (1.0 - scale), lw * scale, lh * scale)
                        bounds = bounds.united(rect)
                    cached = row._r25_fragment_plan = (static, padded_fragment_bounds(row, bounds))
                    row._r25_fragment_plan_key = plan_key
                    row._r25_fragment_plan_builds = int(getattr(row, '_r25_fragment_plan_builds', 0) or 0) + 1
                else:
                    row._r25_fragment_plan_hits = int(getattr(row, '_r25_fragment_plan_hits', 0) or 0) + 1
                static, bounds = cached
                row._last_fragment_local_bounds = QRectF(bounds)
                shakes = row.char_shakes if g.get('LIVE_HISTORY_DRAW_ENABLED', True) else ()
                fragments = []
                for i, item in enumerate(static):
                    if item is None:
                        continue
                    source, cx, cy, scale = item
                    if i < len(shakes):
                        cx += float(shakes[i].get('x', 0) or 0)
                        cy += float(shakes[i].get('y', 0) or 0)
                    fragments.append(QPainter.PixmapFragment.create(QPointF(cx, cy), source, scale, scale, 0.0, 1.0))
                if fragments:
                    painter.setOpacity(max(0.0, min(1.0, float(row.alpha) / 255.0)))
                    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
                    painter.drawPixmapFragments(fragments, sheet)
                return True
            except Exception as exc:
                row._r25_fragment_plan_key = row._r25_fragment_plan = None
                row._disable_row_fragment_batch(f'draw {type(exc).__name__}: {exc}')
                return False

        row_type._draw_row_fragments = draw_row_fragments

        fade_draw_pre = getattr(row_type, 'draw', None)
        if callable(fade_draw_pre):
            @functools.wraps(fade_draw_pre)
            def draw_without_cold_raster(row, painter):
                if (not sprite_sheet_enabled() or not row.text
                        or row.alpha <= int(g.get('FADE_VISUAL_ALPHA_CUTOFF', 0))):
                    return fade_draw_pre(row, painter)
                if not getattr(row, '_limbus_exit_cold_pending', False):
                    signature = g['_fragment_style_signature'](*row_style(row))
                    chars = row_chars(row)
                    shared = getattr(row, '_shared_fragment_atlas', None)
                    own = getattr(row, '_row_fragment_sheet_pixmap', None)
                    if (shared_complete(shared, signature, chars)
                            or (own is not None and not row._row_fragment_sheet_dirty)
                            or (signature and all(sprite_key(signature, ch) in g['_HIRES_GLYPH_SPRITE_CACHE']
                                                  for ch in chars))):
                        return fade_draw_pre(row, painter)
                # The legacy fade renderer can bypass fragments entirely for
                # simple rows. Guard its entry before it can build a cold sprite.
                if row._ensure_row_fragment_sheet() is not None:
                    return fade_draw_pre(row, painter)
                painter.save()
                try:
                    persp = getattr(row, 'persp_transform', None)
                    if persp is not None and not persp.isIdentity():
                        painter.setTransform(persp, True)
                    painter.translate(float(row.x), float(row.y))
                    if getattr(row, '_h54_depth_enabled', False) and callable(g.get('_h54_depth_scale')):
                        level = int(getattr(row, '_h54_depth_level', 1) or 1)
                        layers = int(getattr(row, '_h54_depth_layers', 6) or 6)
                        strength = int(getattr(row, '_h54_depth_strength_pct', 0) or 0)
                        scale = float(g['_h54_depth_scale'](level, layers, strength))
                        if scale < 0.9995:
                            painter.scale(scale, scale)
                    return draw_pending_fragments(row, painter)
                except Exception:
                    return True
                finally:
                    painter.restore()
                    translation = getattr(row, '_h95f5_translation', '')
                    draw_translation = g.get('_h95f7_draw_history_translation')
                    if translation and callable(draw_translation):
                        try:
                            draw_translation(row, painter, translation)
                        except Exception:
                            pass

            row_type.draw = draw_without_cold_raster

    depth_get = None
    depth_names = ('_h57_get_composite_shared', '_h57_composite_cache_key', '_h57_depth_optics',
                   '_h57_layer_crop', '_h56_lowpass_image', '_h62_pack_entries_image',
                   'QApplication', 'QTimer', 'QObject', 'pyqtSignal', 'QImage')
    if all(callable(g.get(name)) for name in depth_names):
        depth_pre, depth_key, optics, crop_glyph, lowpass, pack_image, QApplication, QTimer, QObject, signal, QImage = (
            g[name] for name in depth_names)
        _H57_ASYNC_CACHE = g['_H57_ASYNC_CACHE'] = OrderedDict()
        _H57_SHEET_IMG_CACHE = g['_H57_SHEET_IMG_CACHE'] = OrderedDict()
        _H57_ASYNC_FAILED = g['_H57_ASYNC_FAILED'] = OrderedDict()
        pending = {}
        work = queue.Queue()
        bridge = None
        stopped = False

        def filter_glyph(crop, levels, source_ss):
            span = max(2.0, min(28.0, (2.0 ** levels) * 1.35))
            pad = max(4, min(112, math.ceil(span * source_ss * 1.35)))
            padded = QImage(crop.width() + pad * 2, crop.height() + pad * 2, QImage.Format_ARGB32_Premultiplied)
            if padded.isNull():
                return None
            padded.fill(Qt.transparent)
            qp = QPainter(padded)
            try:
                qp.drawImage(QPointF(pad, pad), crop)
            finally:
                qp.end()
            return lowpass(padded, levels)

        def build_depth(image, cmap, style, chars, parameters):
            blur_levels, blur_alpha, bloom_levels, bloom_alpha, crisp_alpha = parameters
            entries = []
            edge_limit = int(g.get('H57_COMPOSITE_MAX_EDGE', 4096))
            pixel_limit = int(g.get('H57_COMPOSITE_MAX_PIXELS', 6000000))
            area = 0
            for ch in chars:
                base = crop_glyph(image, cmap.get(ch))
                if base is None:
                    return None
                crop, left, top, lw, lh, source_ss = base
                blur = filter_glyph(crop, blur_levels, source_ss)
                if blur is None or blur.isNull():
                    return None
                layers = []
                if bloom_levels > blur_levels and bloom_alpha > 0.001:
                    bloom = filter_glyph(crop, bloom_levels, source_ss)
                    if bloom is not None and not bloom.isNull():
                        layers.append((bloom, bloom_alpha))
                layers.append((blur, blur_alpha))
                if crisp_alpha > 0.001:
                    layers.append((crop, crisp_alpha))
                width = max(layer.width() for layer, _ in layers)
                height = max(layer.height() for layer, _ in layers)
                area += (width + 4) * (height + 4)
                if max(width, height) > edge_limit or area > pixel_limit:
                    return None
                combined = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
                if combined.isNull():
                    return None
                combined.fill(Qt.transparent)
                qp = QPainter(combined)
                try:
                    qp.setRenderHint(QPainter.SmoothPixmapTransform, True)
                    for layer, alpha in layers:
                        qp.setOpacity(max(0.0, min(1.0, float(alpha))))
                        qp.drawImage(QRectF((width - layer.width()) * 0.5, (height - layer.height()) * 0.5,
                                            layer.width(), layer.height()), layer)
                finally:
                    qp.end()
                entries.append((ch, combined, left, top, lw, lh, source_ss))
            return pack_image(entries, style)

        def publish(key, packed):
            watchers = pending.pop(key, None)
            if watchers is None:
                return
            result = None
            if packed is not None:
                try:
                    pixmap = QPixmap.fromImage(packed['image'])
                    if not pixmap.isNull():
                        result = (pixmap, packed['meta'], packed['style_sig'], packed['pixels'])
                except Exception:
                    pass
            if result is None:
                remember(_H57_ASYNC_FAILED, key, True, 128)
                return
            remember(_H57_ASYNC_CACHE, key, result, 64)
            # Bound the resident pixel cost even if all 64 entries are large.
            pixels = sum(material[3] for material in _H57_ASYNC_CACHE.values())
            while len(_H57_ASYNC_CACHE) > 1 and pixels > 16000000:
                pixels -= _H57_ASYNC_CACHE.popitem(last=False)[1][3]
            updated = set()
            for owner_ref, window_ref in watchers.values():
                owner = owner_ref()
                if owner is None or getattr(owner, '_limbus_h57_requested_key', None) != key:
                    continue
                owner._h57_depth_composite_cache = {'key': key, 'shared': result, 'failed': False}
                window = window_ref() if window_ref is not None else None
                if window is not None and id(window) not in updated:
                    updated.add(id(window))
                    try:
                        window.update()
                    except RuntimeError:
                        pass

        class DepthBridge(QObject):
            ready = signal(object)

            def deliver(self, payload):
                publish(*payload)

        def depth_worker(relay):
            _ext_exit_worker_below_normal()
            while True:
                job = work.get()
                if job is None or stopped:
                    return
                key, *args = job
                try:
                    packed = build_depth(*args)
                except Exception:
                    packed = None
                if stopped:
                    return
                try:
                    relay.ready.emit((key, packed))
                except RuntimeError:
                    return
                # Do not keep the last processed source or atlas alive while idle.
                del job, args, packed

        def stop_depth():
            nonlocal stopped
            stopped = True
            pending.clear()
            _H57_ASYNC_CACHE.clear()
            _H57_SHEET_IMG_CACHE.clear()
            while True:
                try:
                    work.get_nowait()
                except queue.Empty:
                    break
            work.put_nowait(None)

        def submit_depth(key, shared, text, level, layers, strength):
            nonlocal bridge
            watchers = pending.get(key)
            if not watchers or not any(ref() is not None for ref, _ in watchers.values()):
                pending.pop(key, None)
                return
            try:
                sheet, cmap, style, _pixels = shared
                chars = tuple(dict.fromkeys(ch for ch in text if not ch.isspace()))
                parameters = optics(level, layers, strength)
                if (not chars or len(chars) > int(g.get('H56_ATLAS_MAX_GLYPHS', 160))
                        or parameters[0] <= 0 or not all(ch in cmap for ch in chars)):
                    publish(key, None)
                    return
                image_key = int(sheet.cacheKey())
                image = _H57_SHEET_IMG_CACHE.get(image_key)
                if image is None:
                    image = sheet.toImage()
                    if image.isNull():
                        publish(key, None)
                        return
                    image.setDevicePixelRatio(1.0)
                    remember(_H57_SHEET_IMG_CACHE, image_key, image, 8)
                else:
                    _H57_SHEET_IMG_CACHE.move_to_end(image_key)
                if bridge is None:
                    app = QApplication.instance()
                    if app is None:
                        pending.pop(key, None)
                        return
                    relay = DepthBridge()
                    relay.ready.connect(relay.deliver, Qt.QueuedConnection)
                    app.aboutToQuit.connect(stop_depth)
                    threading.Thread(target=depth_worker, args=(relay,),
                                     name='LimbusLyric-H57DepthWorker', daemon=True).start()
                    bridge = relay
                work.put_nowait((key, image, dict(cmap), style, chars, parameters))
            except Exception:
                publish(key, None)

        @functools.wraps(depth_pre)
        def depth_get(owner, shared, text, level, layers, strength_pct):
            if owner is None or not shared or not text or stopped:
                return None
            try:
                key = depth_key(shared, text, level, layers, strength_pct)
                owner._limbus_h57_requested_key = key
                local = getattr(owner, '_h57_depth_composite_cache', None)
                if isinstance(local, dict) and local.get('key') == key and local.get('shared') is not None:
                    return local['shared']
                hit = _H57_ASYNC_CACHE.get(key)
                if hit is not None:
                    _H57_ASYNC_CACHE.move_to_end(key)
                    owner._h57_depth_composite_cache = {'key': key, 'shared': hit, 'failed': False}
                    return hit
                if key in _H57_ASYNC_FAILED:
                    _H57_ASYNC_FAILED.move_to_end(key)
                    return None
                watchers = pending.get(key)
                if watchers is None and len(pending) >= 16:
                    return None
                if watchers is None or id(owner) not in watchers:
                    owner_ref = weakref.ref(owner)
                    window_ref = (owner_ref if window_type is not None and isinstance(owner, window_type)
                                  else getattr(owner, '_limbus_exit_window_ref', None))
                    if watchers is None:
                        pending[key] = {id(owner): (owner_ref, window_ref)}
                        try:
                            QTimer.singleShot(0, lambda: submit_depth(key, shared, str(text), level, layers, strength_pct))
                        except Exception:
                            pending.pop(key, None)
                    else:
                        watchers[id(owner)] = (owner_ref, window_ref)
            except Exception:
                pass
            return None

        g['_h57_get_composite_shared'] = depth_get

    make_history_pre = getattr(window_type, '_make_history_line', None)
    if callable(make_history_pre):
        @functools.wraps(make_history_pre)
        def make_history(window, *args, **kwargs):
            row = make_history_pre(window, *args, **kwargs)
            if row is None:
                return row
            try:
                row._limbus_exit_window_ref = weakref.ref(window)
                if callable(QTransform):
                    row._limbus_exit_wrap_coordinates = WrapCoordinates(row)
                level = int(getattr(row, '_h54_depth_level', 1) or 1)
                shared = getattr(row, '_shared_fragment_atlas', None)
                if sprite_sheet_enabled():
                    signature = g['_fragment_style_signature'](*row_style(row))
                    chars = row_chars(row)
                    if signature:
                        shared = restore_shared_sheet(window, row, signature, chars)
                        if shared is None:
                            cache = g['_HIRES_GLYPH_SPRITE_CACHE']
                            missing = tuple(ch for ch in chars if sprite_key(signature, ch) not in cache)
                            if missing:
                                row._limbus_exit_cold_pending = True
                                queue_exit_glyphs(row, signature, missing)
                strength = int(getattr(row, '_h54_depth_strength_pct', g.get('H53_DEPTH_DEFAULT_STRENGTH', 55)) or 0)
                if depth_get is not None and getattr(row, '_h54_depth_enabled', False) and level > 1 and shared and strength > 0:
                    default_layers = int(g.get('H53_DEPTH_DEFAULT_LAYERS', 6))
                    layers = max(2, min(6, int(getattr(row, '_h54_depth_layers', default_layers) or default_layers)))
                    depth_get(row, shared, row.text, level, layers, strength)
            except Exception:
                pass
            return row

        window_type._make_history_line = make_history

    def mark_exit_active():
        sidecar = sys.modules.get('limbus_fast_glyph')
        mark = getattr(sidecar, 'mark_exit_active', None)
        if callable(mark):
            try:
                mark(0.18)
            except Exception:
                pass

    begin_pre = getattr(row_type, 'begin_fade', None)
    if callable(begin_pre):
        @functools.wraps(begin_pre)
        def begin_fade(row, *args, **kwargs):
            mark_exit_active()
            return begin_pre(row, *args, **kwargs)

        row_type.begin_fade = begin_fade

    update_pre = getattr(window_type, 'update_fading', None)
    if callable(update_pre):
        @functools.wraps(update_pre)
        def update_fading(window, *args, **kwargs):
            if getattr(window, 'fading_lines', None):
                mark_exit_active()
            return update_pre(window, *args, **kwargs)

        window_type.update_fading = update_fading

    # Pre-initialize heavy private artistic TTF faces off the GUI thread once
    # after startup so the first random-font song switch never stalls ~350 ms.
    if callable(g.get('QPainterPath')) and callable(g.get('QTimer')) and not g.get('_limbus_font_face_prewarm_scheduled'):
        g['_limbus_font_face_prewarm_scheduled'] = True
        QPainterPath = g['QPainterPath']

        def _prewarm_artistic_font_faces():
            _ext_exit_worker_below_normal()
            try:
                families = []
                seen = set()
                try:
                    for fam in (load_ext_settings(peek=True).get('random_font') or {}).get('families') or ():
                        name = str(fam or '').strip()
                        if name and name not in seen:
                            seen.add(name)
                            families.append(name)
                except Exception:
                    pass
                try:
                    for item in load_named_fonts() or ():
                        name = str((item or {}).get('family') or '').strip()
                        if name and name not in seen:
                            seen.add(name)
                            families.append(name)
                except Exception:
                    pass
                if not families:
                    return
                base_pt = 25
                try:
                    cfg = char_size_cfg()
                    if cfg.get('enabled'):
                        base_pt = max(CHAR_SIZE_MIN_PT, min(CHAR_SIZE_MAX_PT, _as_int(cfg.get('min_pt'), 25)))
                except Exception:
                    pass
                for fam in families[:16]:
                    for italic in (False, True):
                        try:
                            f = QFont(fam, int(base_pt))
                            f.setItalic(italic)
                            path = QPainterPath()
                            path.addText(0.0, 0.0, f, '字')
                        except Exception:
                            pass
                    time.sleep(0.015)
            except Exception:
                pass

        try:
            g['QTimer'].singleShot(1200, lambda: threading.Thread(
                target=_prewarm_artistic_font_faces, name='LimbusLyric-FontFaceWarm', daemon=True).start())
        except Exception:
            pass


# limbus-screen-guard-spacing-v1
# limbus-screen-guard-shared-glyph-metrics
_SCREEN_GUARD_RUNTIME = {'options': None, 'window_ref': None, 'host': None}


def _screen_guard_options(raw):
    raw = raw if isinstance(raw, dict) else {}
    options = {key: raw[key] if type(raw.get(key)) is bool else True
               for key in ('enabled', 'avoid_taskbar', 'strict_edge_clamp')}
    last = raw.get('last_screen')
    options['last_screen'] = dict(last) if isinstance(last, dict) else {}
    return options


def screen_guard_cfg():
    return load_ext_settings(peek=True)['screen_guard']


def save_screen_guard_cfg(**changes):
    saved = save_ext_settings({'screen_guard': changes})
    options = _screen_guard_options(saved.get('screen_guard'))
    _SCREEN_GUARD_RUNTIME['options'] = options
    return options


def _screen_guard_find_screen(widget=None):
    q = _qt()
    app = q['QtWidgets'].QApplication.instance()
    if app is None:
        return None
    screens = app.screens()
    if widget is not None:
        try:
            screen = widget.screen()
            if screen is not None and screen in screens:
                return screen
        except (AttributeError, RuntimeError):
            pass
        screen = getattr(widget, '_screen_object', None)
        if screen is not None and screen in screens:
            return screen
    try:
        point = (widget.mapToGlobal(widget.rect().center()) if widget is not None
                 else q['QtGui'].QCursor.pos())
        screen = app.screenAt(point)
        if screen is not None:
            return screen
    except (AttributeError, RuntimeError):
        pass
    return app.primaryScreen()


def _screen_guard_read_screen(screen):
    app = _qt()['QtWidgets'].QApplication.instance()
    gx, gy, gw, gh = screen.geometry().getRect()
    ax, ay, aw, ah = screen.availableGeometry().getRect()
    dpr = float(screen.devicePixelRatio() or 1.0)
    dpi_x = float(screen.logicalDotsPerInchX() or 96.0)
    dpi_y = float(screen.logicalDotsPerInchY() or 96.0)
    return {
        'name': str(screen.name() or ''), 'geom': (gx, gy, gw, gh), 'avail': (ax, ay, aw, ah),
        'insets_px': (max(0, ax - gx), max(0, ay - gy), max(0, gx + gw - ax - aw), max(0, gy + gh - ay - ah)),
        'dpr': dpr, 'dpi_x': dpi_x, 'dpi_y': dpi_y,
        'scale_pct': int(round(max(dpr, dpi_x / 96.0, dpi_y / 96.0) * 100)),
        'hz': float(screen.refreshRate() or 60.0), 'screen_count': len(app.screens()) if app is not None else 0,
    }


def read_device_screen_metrics(widget=None):
    screen = _screen_guard_find_screen(widget)
    return _screen_guard_read_screen(screen) if screen is not None else {}


def _screen_guard_show_metrics(window):
    ref = getattr(window, '_ext_screen_detail_ref', None)
    label = ref() if ref is not None else None
    if label is None:
        return
    metrics = getattr(window, '_ext_screen_metrics', None)
    if not metrics:
        label.setText('暂未读取到显示器')
        return
    _, _, gw, gh = metrics['geom']
    _, _, aw, ah = metrics['avail']
    dpr = metrics['dpr']
    sides = [f'{side} {round(value * dpr)}px'
             for side, value in zip(('左', '顶', '右', '底'), metrics['insets_px']) if value]
    taskbar = '，任务栏' + '、'.join(sides) if sides else ''
    enabled = (_SCREEN_GUARD_RUNTIME['options'] or {}).get('enabled', True)
    state = '已开启' if enabled else '已关闭'
    label.setText(f"已同步 {metrics['name'] or '当前显示器'} · {round(gw*dpr)}×{round(gh*dpr)}"
                  f"（可用 {round(aw*dpr)}×{round(ah*dpr)}{taskbar}）· {metrics['scale_pct']}% 缩放"
                  f" · {metrics['hz']:g}Hz · 边缘防裁切{state}")


def _screen_guard_bind_screen(window, screen):
    app = _qt()['QtWidgets'].QApplication.instance()
    binding = getattr(window, '_ext_screen_binding', None)
    if binding is None:
        window_ref = weakref.ref(window)
        groups = {}

        def disconnect(key):
            _, links = groups.pop(key, (None, ()))
            for signal, slot in links:
                try:
                    signal.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass

        def cleanup(*_args):
            for key in tuple(groups):
                disconnect(key)

        def refresh(target=None):
            live = window_ref()
            if live is None or getattr(live, '_ext_screen_syncing', False):
                return
            try:
                sync_window_to_screen(live, target)
                _screen_guard_correct_active(live)
                live.update()
            except Exception as exc:
                log('显示器变更同步失败', exc=exc)

        def screen_changed(next_screen):
            refresh(next_screen)

        def screen_metrics_changed(*_args):
            live = window_ref()
            refresh(getattr(live, '_screen_object', None))

        def topology_changed(*_args):
            refresh()

        window.destroyed.connect(cleanup)
        binding = (groups, disconnect, screen_changed, screen_metrics_changed, topology_changed)
        window._ext_screen_binding = binding
    groups, disconnect, screen_changed, screen_metrics_changed, topology_changed = binding

    def connect(key, owner, specifications):
        if groups.get(key, (None,))[0] is owner:
            return
        disconnect(key)
        if owner is None:
            return
        links = []
        for name, slot in specifications:
            signal = getattr(owner, name, None)
            if signal is not None:
                signal.connect(slot)
                links.append((signal, slot))
        groups[key] = (owner, links)

    connect('screen', screen, [(name, screen_metrics_changed) for name in (
        'geometryChanged', 'availableGeometryChanged', 'logicalDotsPerInchChanged', 'refreshRateChanged',
    )])
    connect('app', app, [(name, topology_changed) for name in ('primaryScreenChanged', 'screenAdded', 'screenRemoved')])
    connect('handle', window.windowHandle(), [('screenChanged', screen_changed)])


def _screen_guard_safe_geometry(screen, rect=None):
    if screen is None:
        return rect
    full = screen.geometry()
    if not (_SCREEN_GUARD_RUNTIME['options'] or {}).get('avoid_taskbar', True):
        return full if rect is None else rect
    work = screen.availableGeometry()
    if work.isValid() and work != full:
        return work
    # Auto-hide can report a full-monitor work area. Avoid DWM fullscreen classification.
    return full.adjusted(0, 0, 0, -1 if full.height() > 1 else 0)


def sync_window_to_screen(window, screen=None, metrics=None):
    if window is None or getattr(window, '_ext_screen_syncing', False):
        return {}
    screen = screen if screen is not None else _screen_guard_find_screen(window)
    if screen is None:
        return {}
    window._ext_screen_syncing = True
    try:
        metrics = metrics if metrics is not None else _screen_guard_read_screen(screen)
        geometry = _screen_guard_safe_geometry(screen)
        window._screen_object = screen
        window.screen_w, window.screen_h = geometry.width(), geometry.height()
        window._display_refresh_hz = metrics['hz']
        window._ext_screen_metrics = metrics
        window._ext_screen_wrap_key = (geometry.getRect(), metrics['insets_px'], metrics['scale_pct'])
        _SCREEN_GUARD_RUNTIME['window_ref'] = weakref.ref(window)
        if window.geometry() != geometry:
            window.setGeometry(geometry)
        _screen_guard_bind_screen(window, screen)
        _screen_guard_show_metrics(window)
        return metrics
    finally:
        window._ext_screen_syncing = False


def _screen_guard_painter_window(painter):
    ref = getattr(painter, 'window_ref', None)
    if ref is not None:
        window = ref()
        if window is not None:
            return window
    device = getattr(painter, 'device', None)
    if callable(device):
        target = device()
        if getattr(target, '_ext_screen_metrics', None):
            return target
    fallback = _SCREEN_GUARD_RUNTIME['window_ref']
    return fallback() if fallback is not None else None


def _screen_guard_wrap_plan_key(painter):
    options = _SCREEN_GUARD_RUNTIME['options'] or {}
    window = _screen_guard_painter_window(painter)
    return (options.get('enabled', True), options.get('avoid_taskbar', True),
            options.get('strict_edge_clamp', True), getattr(window, '_ext_screen_wrap_key', None))


def _screen_guard_viewport(width, height, window):
    options = _SCREEN_GUARD_RUNTIME['options'] or {}
    metrics = getattr(window, '_ext_screen_metrics', None) or {}
    scale = float(metrics.get('scale_pct', 100)) / 100.0
    left = top = right = bottom = 0
    if options.get('avoid_taskbar', True):
        try:
            bounds = window.geometry()
            work = bounds.intersected(window._screen_object.availableGeometry())
            if not work.isEmpty():
                left, top = work.left() - bounds.left(), work.top() - bounds.top()
                right, bottom = bounds.right() - work.right(), bounds.bottom() - work.bottom()
        except (AttributeError, RuntimeError):
            left, top, right, bottom = metrics.get('insets_px', (0, 0, 0, 0))
    pad = max(14.0, round(12.0 * scale))
    pad_x = min(pad, max(0.0, (width - left - right - 1.0) / 4.0))
    pad_y = min(pad, max(0.0, (height - top - bottom - 1.0) / 4.0))
    visible = (float(left + pad_x), float(top + pad_y), float(width - right - pad_x), float(height - bottom - pad_y))
    if visible[2] <= visible[0] or visible[3] <= visible[1]:
        return (0.0, 0.0, float(width), float(height))
    return visible


def _screen_guard_axis_shift(start, end, lower, upper):
    if end - start > upper - lower or start < lower:
        return lower - start
    return min(0.0, upper - end)


def _screen_guard_correct_active(window):
    options = _SCREEN_GUARD_RUNTIME['options'] or {}
    text = str(getattr(window, 'full_text', '') or '')
    window._ext_screen_force_wrap = False
    if not options.get('enabled', True) or not text or not hasattr(window, 'compute_perspective'):
        return False
    g = _SCREEN_GUARD_RUNTIME['host'] or {}
    geometry_types = ('QRectF', 'QTransform')
    if not all(name in g for name in geometry_types):
        return False
    QRectF, QTransform = (g[name] for name in geometry_types)
    width, height = max(1, window.width()), max(1, window.height())
    visible = _screen_guard_viewport(width, height, window)
    safe = visible
    region_rect = g.get('_h95f5_region_rect_px')
    if callable(region_rect):
        region = region_rect(width, height, getattr(window, '_h95f5_region_mode', 'full'),
                             getattr(window, '_h95f5_region_left', 5), getattr(window, '_h95f5_region_right', 95),
                             getattr(window, '_h95f5_region_top', 8), getattr(window, '_h95f5_region_bottom', 92),
                             getattr(window, '_h95f5_region_safe', 0))
        intersection = (max(visible[0], region[0]), max(visible[1], region[1]),
                        min(visible[2], region[2]), min(visible[3], region[3]))
        if intersection[2] > intersection[0] and intersection[3] > intersection[1]:
            safe = intersection

    angle = math.radians(float(getattr(window, 'angle', 0.0)))
    direction = math.cos(angle), math.sin(angle)
    glyph_height, advances, glyph_bounds = _ext_text_metrics(window.font, text, g)
    scales = list(getattr(window, '_audio_emphasis_latched_scales', ()) or ())
    char_cfg = char_size_cfg()
    if char_cfg.get('enabled'):
        random_scales = char_scales_for_window(window, char_cfg)
        scales = [max(float(scales[i]) if i < len(scales) else 1.0, float(scale))
                  for i, scale in enumerate(random_scales)]
    spacing = float(getattr(window, 'spacing', 0.0))
    offsets = g.get('_audio_emphasis_cursor_offsets')
    cursors = offsets(advances, scales, spacing) if callable(offsets) else None
    stroke = float(getattr(window, 'stroke_width', 0.0) or 0.0) if getattr(window, 'outline_enabled', True) else 0.0
    glow = float(getattr(window, 'glow_size', 0.0) or 0.0) if getattr(window, 'glow', False) else 0.0
    glow_pad = g.get('_soft_glow_pad')
    halo = float(glow_pad(glow)) if glow and callable(glow_pad) else glow * 1.18
    shake = abs(float(getattr(window, 'shake_intensity', 0.0) or 0.0))
    shadow = 3.0 if getattr(window, 'shadow_enabled', False) else 0.0
    depth_scale = 1.0
    depth_margin = 0.0
    scale_depth = g.get('_h54_depth_scale')
    if getattr(window, '_h54_depth_enabled', False) and callable(scale_depth):
        default_layers = int(g.get('H53_DEPTH_DEFAULT_LAYERS', 6))
        level = int(getattr(window, '_h54_active_depth_level', 1) or 1)
        layers = max(2, min(6, int(getattr(window, '_h54_depth_layers', default_layers) or default_layers)))
        strength = int(getattr(window, '_h54_depth_strength_pct', g.get('H53_DEPTH_DEFAULT_STRENGTH', 55)) or 0)
        depth_scale = float(scale_depth(level, layers, strength))
        optical_margin = g.get('_h57_optical_margin')
        if level > 1 and strength > 0 and callable(optical_margin):
            depth_margin = float(optical_margin(level, layers, strength))

    glyph_pad = max(3.0, stroke + 2.0, halo + 2.0, shadow + 2.0) + 1.0
    motion_pad = shake + depth_margin

    def glyph_boxes(lane, lane_height, widths, bounds, lane_spacing, origin, axes, factors=(), positions=None):
        boxes = []
        cursor = 0.0
        baseline = lane_height / 3.0
        for i, ch in enumerate(lane):
            pos = float(positions[i]) if positions is not None else cursor
            cursor += float(widths[i]) + lane_spacing
            if ch.isspace():
                continue
            br = bounds[i]
            if br.isEmpty():
                continue
            scale = max(1.0, float(factors[i])) if i < len(factors) else 1.0
            ox, oy = origin[0] + axes[0] * pos, origin[1] + axes[1] * pos
            x, y = br.left() - glyph_pad, baseline + br.top() - glyph_pad
            gw, gh = br.width() + glyph_pad * 2.0, br.height() + glyph_pad * 2.0
            # The sprite/fragment renderer scales around its centre and 0.82-height anchor.
            x += ox + gw * 0.5 * (1.0 - scale)
            y += oy + gh * 0.82 * (1.0 - scale)
            boxes.append(QRectF(x - motion_pad, y - motion_pad,
                                gw * scale + motion_pad * 2.0, gh * scale + motion_pad * 2.0))
        return boxes

    boxes = glyph_boxes(text, glyph_height, advances, glyph_bounds, spacing, (0.0, 0.0), direction, scales, cursors)
    translation_for_line = g.get('_h95f5_translation_for_line')
    translation_layout = g.get('_h95f10f4_translation_layout')
    translation = translation_for_line(window) if callable(translation_for_line) else ''
    if translation:
        base_font = g.get('_h95f10f4_translation_base_font')
        lane_font = g.get('_h95f6_lane_font')
        lane_spacing = g.get('_h95f6_lane_spacing')
        if all(callable(fn) for fn in (base_font, lane_font, lane_spacing)):
            # Match the native translation layout on a cold lane without its
            # per-layout QFontMetrics allocation.
            scale_default = g.get('H95F6_TRANSLATION_SCALE_DEFAULT', 74)
            gap_default = g.get('H95F5_TRANSLATION_GAP_DEFAULT', 8)
            scale_pct = int(getattr(window, '_h95f5_translation_scale_pct', scale_default) or scale_default)
            gap = int(getattr(window, '_h95f5_translation_gap_px', gap_default) or gap_default)
            font = lane_font(base_font(window, translation, False), scale_pct)
            translated_height, widths, bounds = _ext_text_metrics(font, translation, g)
            layout_spacing = spacing or 5.0
            tsp = lane_spacing(layout_spacing, scale_pct)
            main_len = sum(advances) + (len(text) - 1) * layout_spacing
            translated_len = sum(widths) + (len(translation) - 1) * tsp
            shift = (main_len - translated_len) * 0.5
            offset = glyph_height + max(2.0, float(gap)) + translated_height * 0.10
            ax, ay = direction
            ox, oy = ax * shift - ay * offset, ay * shift + ax * offset
            if getattr(window, 'horizontal_wrap', False) or options.get('strict_edge_clamp', True):
                oy += _bilingual_wrap_extra(main_len * abs(ax), glyph_height, width)
            boxes.extend(glyph_boxes(translation, translated_height, widths, bounds, tsp, (ox, oy), direction))
        elif callable(translation_layout):
            layout = translation_layout(window, translation, False)
            if layout:
                font, ox, oy, ax, ay, tsp, _, _ = layout
                translated_height, widths, bounds = _ext_text_metrics(font, translation, g)
                boxes.extend(glyph_boxes(translation, translated_height, widths, bounds, tsp, (ox, oy), (ax, ay)))
    if not boxes:
        return False

    moved = False
    window.compute_perspective()
    for attempt in range(5):
        transform = QTransform(window.persp_transform)
        transform.translate(window.x, window.y)
        if depth_scale < 0.9995:
            transform.scale(depth_scale, depth_scale)
        projected = transform.mapRect(boxes[0])
        for box in boxes[1:]:
            projected = projected.united(transform.mapRect(box))
        left, top, right, bottom = projected.left(), projected.top(), projected.right(), projected.bottom()
        if not all(math.isfinite(value) for value in (left, top, right, bottom)):
            return moved
        dx = _screen_guard_axis_shift(left, right, safe[0], safe[2])
        dy = _screen_guard_axis_shift(top, bottom, safe[1], safe[3])
        if attempt == 4 or max(abs(dx), abs(dy)) < 0.05:
            break
        window.x += max(-width, min(width, dx))
        window.y += max(-height, min(height, dy))
        window.compute_perspective()
        moved = True
    window._ext_screen_force_wrap = projected.width() > safe[2] - safe[0]
    recent = getattr(window, '_placement_recent', None)
    if recent:
        centre = projected.center()
        recent[-1] = (float(centre.x()), float(centre.y()), float(window.angle))
    return moved


def apply_device_screen_calibration(panel, save=True):
    screen = _screen_guard_find_screen(panel)
    metrics = read_device_screen_metrics(panel)
    window = getattr(panel, 'lyric_window', None)
    if not metrics or screen is None or window is None:
        return {}
    options = dict(enabled=True, avoid_taskbar=True, strict_edge_clamp=True, last_screen=metrics)
    if save:
        save_screen_guard_cfg(**options)
    else:
        _SCREEN_GUARD_RUNTIME['options'] = options
    sync_window_to_screen(window, screen, metrics)
    controls = [getattr(panel, name, None) for name in ('h95f5_region_safe', 'h95f6_region_safe')]
    authority = next((control for control in controls if control is not None), None)
    if authority is not None and authority.value() == 0:
        for control in controls:
            if control is not None:
                signals_blocked = control.blockSignals(True)
                try:
                    control.setValue(3)
                finally:
                    control.blockSignals(signals_blocked)
        panel._h95f5_region_safe = window._h95f5_region_safe = 3
    g = _SCREEN_GUARD_RUNTIME['host'] or {}
    apply_region = g.get('_h95f5_apply_panel_settings')
    if callable(apply_region):
        apply_region(panel, bool(save), False)
    refresh_preview = g.get('_r22_region_summary')
    if callable(refresh_preview):
        refresh_preview(panel)
    check = getattr(panel, '_ext_screen_guard_check', None)
    if check is not None:
        blocked = check.blockSignals(True)
        try:
            check.setChecked(True)
        finally:
            check.blockSignals(blocked)
    _screen_guard_correct_active(window)
    _screen_guard_show_metrics(window)
    window.update()
    return metrics


def _patch_screen_guard_and_spacing(module_globals):
    g = module_globals
    if g.get('_limbus_screen_guard_spacing_patched'):
        return
    g['_limbus_screen_guard_spacing_patched'] = True
    _SCREEN_GUARD_RUNTIME['host'] = g
    _SCREEN_GUARD_RUNTIME['options'] = screen_guard_cfg()
    window_cls, panel_cls = g.get('LyricWindow'), g.get('ControlPanel')
    geometry_pre = getattr(window_cls, 'setGeometry', None)
    if callable(geometry_pre):
        @functools.wraps(geometry_pre)
        def guarded_geometry(window, *args, **kwargs):
            options = _SCREEN_GUARD_RUNTIME['options'] or {}
            if options.get('avoid_taskbar', True) and not kwargs and len(args) in (1, 4):
                try:
                    q = _qt()
                    rect = args[0] if len(args) == 1 else q['QtCore'].QRect(*args)
                    # Match the requested monitor, not the one the window is leaving.
                    app = q['QtWidgets'].QApplication.instance()
                    screens = app.screens() if app is not None else ()
                    target = next((s for s in screens if rect.contains(s.geometry())), None)
                    if target is not None:
                        safe = _screen_guard_safe_geometry(target, rect)
                        window.screen_w, window.screen_h = safe.width(), safe.height()
                        args = (safe,) if len(args) == 1 else safe.getRect()
                except (AttributeError, RuntimeError, TypeError):
                    pass
            return geometry_pre(window, *args, **kwargs)

        window_cls.setGeometry = guarded_geometry

    def guard_screen_selection(original):
        @functools.wraps(original)
        def select(*args, **kwargs):
            result = original(*args, **kwargs)
            try:
                owner = args[0] if args else kwargs.get('window', kwargs.get('panel'))
                window = getattr(owner, 'lyric_window', owner)
                if window_cls is not None and isinstance(window, window_cls):
                    # H51 writes the full monitor dimensions again after setGeometry.
                    previous = (window.screen_w, window.screen_h)
                    sync_window_to_screen(window)
                    if previous != (window.screen_w, window.screen_h):
                        window.compute_perspective()
                        window.update()
            except (AttributeError, RuntimeError, TypeError):
                pass
            return result
        return select

    for name in ('_h51_apply_screen_selection', '_h51_apply_target_screen'):
        original = g.get(name)
        if callable(original):
            g[name] = guard_screen_selection(original)

    wrap_pre = g.get('_device_space_staggered_wrap_adjust')
    if callable(wrap_pre):
        @functools.wraps(wrap_pre)
        def wrap_at_safe_edge(painter, local_rect, screen_width, screen_height, line_height):
            options = _SCREEN_GUARD_RUNTIME['options'] or {}
            if not options.get('enabled', True) or not options.get('strict_edge_clamp', True):
                return wrap_pre(painter, local_rect, screen_width, screen_height, line_height)
            if painter is None or float(screen_width or 0.0) <= 1.0:
                return 0.0, 0.0, 0
            try:
                viewport = _screen_guard_viewport(float(screen_width), max(1.0, float(screen_height or 1.0)),
                                                   _screen_guard_painter_window(painter))
                vis_l, vis_t, vis_r, vis_b = viewport
                tr = painter.transform()
                mapped = tr.mapRect(local_rect)
                left, top, right, bottom = mapped.left(), mapped.top(), mapped.right(), mapped.bottom()
                if left >= vis_l and right <= vis_r and top >= vis_t and bottom <= vis_b:
                    return 0.0, 0.0, 0
                vis_w = vis_r - vis_l
                height = float(line_height or 48.0)
                guard = min(vis_w * 0.28, max(height * 1.9, 96.0))
                wrap_span = max(160.0, vis_w - guard)
                cycle = 0
                if right > vis_r and left >= vis_l:
                    cycle = 1 + math.floor((right - vis_r) / wrap_span)
                elif left < vis_l and right <= vis_r:
                    cycle = -(1 + math.floor((vis_l - left) / wrap_span))
                dx = -cycle * wrap_span
                dx += _screen_guard_axis_shift(left + dx, right + dx, vis_l, vis_r)
                lane = max(height * 1.15, height + 8.0)
                dy = abs(cycle) * lane * (1.0 if mapped.center().y() < (vis_t + vis_b) * 0.5 else -1.0)
                dy += _screen_guard_axis_shift(top + dy, bottom + dy, vis_t, vis_b)
                inverse, valid = tr.inverted()
                if not valid:
                    return 0.0, 0.0, 0
                QPointF, QRectF = g['QPointF'], g['QRectF']
                anchor = local_rect.center()
                point = tr.map(anchor)
                target = inverse.map(QPointF(point.x() + dx, point.y() + dy))
                for _ in range(2):
                    # A projective local shift changes all four transformed corners.
                    shifted = QRectF(local_rect).translated(target.x() - anchor.x(), target.y() - anchor.y())
                    after = tr.mapRect(shifted)
                    rx = _screen_guard_axis_shift(after.left(), after.right(), vis_l, vis_r)
                    ry = _screen_guard_axis_shift(after.top(), after.bottom(), vis_t, vis_b)
                    if max(abs(rx), abs(ry)) < 0.05:
                        break
                    point = tr.map(target)
                    target = inverse.map(QPointF(point.x() + rx, point.y() + ry))
                return target.x() - anchor.x(), target.y() - anchor.y(), int(cycle)
            except Exception:
                return wrap_pre(painter, local_rect, screen_width, screen_height, line_height)

        g['_device_space_staggered_wrap_adjust'] = wrap_at_safe_edge

    place_pre = getattr(window_cls, 'place_randomly', None)
    if callable(place_pre):
        @functools.wraps(place_pre)
        def place_with_guard(window, *args, **kwargs):
            result = place_pre(window, *args, **kwargs)
            try:
                _screen_guard_correct_active(window)
            except Exception as exc:
                log('歌词出生位置校正失败', exc=exc)
            return result

        window_cls.place_randomly = place_with_guard

    reconcile_pre = g.get('_h95f5_reconcile_active_group')
    if callable(reconcile_pre):
        @functools.wraps(reconcile_pre)
        def reconcile_with_guard(window):
            moved = reconcile_pre(window)
            try:
                return _screen_guard_correct_active(window) or moved
            except Exception:
                return moved

        g['_h95f5_reconcile_active_group'] = reconcile_with_guard

    def needs_wrap(window):
        options = _SCREEN_GUARD_RUNTIME['options'] or {}
        return (options.get('enabled', True) and options.get('strict_edge_clamp', True)
                and getattr(window, '_ext_screen_force_wrap', False) and not getattr(window, 'horizontal_wrap', False))

    def wrap_oversized(original):
        @functools.wraps(original)
        def render(window, *args, **kwargs):
            if not needs_wrap(window):
                return original(window, *args, **kwargs)
            window.horizontal_wrap = True
            try:
                return original(window, *args, **kwargs)
            finally:
                window.horizontal_wrap = False
        return render

    for method in ('paintEvent', '_make_history_line'):
        original = getattr(window_cls, method, None)
        if callable(original):
            setattr(window_cls, method, wrap_oversized(original))

    window_init_pre = getattr(window_cls, '__init__', None) if window_cls is not None else None
    if callable(window_init_pre):
        @functools.wraps(window_init_pre)
        def init_window(window, *args, **kwargs):
            window_init_pre(window, *args, **kwargs)
            try:
                sync_window_to_screen(window)
            except Exception as exc:
                log('歌词窗读取显示器失败', exc=exc)
        window_cls.__init__ = init_window

    show_pre = getattr(window_cls, 'showEvent', None)
    if callable(show_pre):
        @functools.wraps(show_pre)
        def watch_native_screen(window, event):
            result = show_pre(window, event)
            try:
                sync_window_to_screen(window)
            except (AttributeError, RuntimeError):
                pass
            return result
        window_cls.showEvent = watch_native_screen

    panel_init_pre = getattr(panel_cls, '__init__', None) if panel_cls is not None else None
    if callable(panel_init_pre):
        @functools.wraps(panel_init_pre)
        def init_panel(panel, *args, **kwargs):
            saved_spacing = None
            load = g.get('load_all_config')
            if callable(load):
                try:
                    saved_spacing = float((load().get('settings') or {}).get('spacing'))
                except (AttributeError, TypeError, ValueError, OSError):
                    pass
            panel_init_pre(panel, *args, **kwargs)
            try:
                install_panel_controls(panel, saved_spacing)
            except Exception as exc:
                log('屏幕校准与字间距控件安装失败', exc=exc)

        def install_panel_controls(panel, saved_spacing):
            window = getattr(panel, 'lyric_window', None)
            spin = getattr(panel, 'spacing_spin', None)
            if spin is not None:
                spin.setRange(-10.0, 100.0)
                spin.setToolTip('字间距可设为 -10.0 至 100.0 px')
                if saved_spacing is not None and 30.0 < saved_spacing <= 100.0:
                    spin.setValue(saved_spacing)
                    if window is not None:
                        window.spacing = float(spin.value())
            if window is None:
                return
            card = getattr(panel, 'h95f6_region_card', None)
            if card is None:
                card = getattr(panel, 'h95f5_card', None)
            if card is not None and card.layout() is not None:
                widgets = _qt()['QtWidgets']
                check = widgets.QCheckBox('边缘防裁切保护', card)
                check.setChecked((_SCREEN_GUARD_RUNTIME['options'] or {}).get('enabled', True))
                button = widgets.QPushButton('读取设备屏幕设置（一键校准）', card)
                label = widgets.QLabel('', card)
                label.setObjectName('trackDetail')
                label.setTextFormat(_qt()['Qt'].PlainText)
                label.setWordWrap(True)
                bar = widgets.QHBoxLayout()
                bar.addWidget(check)
                bar.addWidget(button)
                bar.addStretch()
                card.layout().addLayout(bar)
                card.layout().addWidget(label)
                panel._ext_screen_guard_check = check
                panel._ext_screen_calibration_button = button
                panel._ext_screen_calibration_detail = label
                window._ext_screen_detail_ref = weakref.ref(label)
                panel_ref = weakref.ref(panel)

                def calibrate(_checked=False):
                    live = panel_ref()
                    if live is not None:
                        try:
                            apply_device_screen_calibration(live, save=True)
                        except Exception as exc:
                            label.setText('屏幕校准失败，请重试')
                            log('屏幕校准失败', exc=exc)

                def toggle_guard(enabled):
                    try:
                        save_screen_guard_cfg(enabled=bool(enabled))
                        _screen_guard_correct_active(window)
                        _screen_guard_show_metrics(window)
                        window.update()
                    except Exception as exc:
                        label.setText('边缘防裁切设置保存失败')
                        log('边缘防裁切设置保存失败', exc=exc)

                button.clicked.connect(calibrate)
                check.toggled.connect(toggle_guard)
            sync_window_to_screen(window)

        panel_cls.__init__ = init_panel


def _patch_default_cover(panel_cls):
    """Supply the bundled cover only after the host has restored the panel settings."""
    if panel_cls is None or getattr(panel_cls, '_ext_default_cover_patched', False):
        return
    original_init = panel_cls.__init__

    def wrap_selection(original, dismissed):
        @functools.wraps(original)
        def select(panel, *args, **kwargs):
            result = original(panel, *args, **kwargs)
            # Cancelling the chooser after a clear must leave the opt-out intact.
            if bool(getattr(panel, '_background_path', '')) != dismissed:
                try:
                    save_ext_settings({'default_cover_dismissed': dismissed})
                except Exception as exc:
                    _settings_save_failed(panel, '默认封面偏好', exc)
            return result
        return select

    for name, dismissed in (('_clear_background_image', True), ('_choose_background_image', False)):
        method = getattr(panel_cls, name, None)
        if callable(method):
            setattr(panel_cls, name, wrap_selection(method, dismissed))

    @functools.wraps(original_init)
    def init_with_cover(panel, *args, **kwargs):
        original_init(panel, *args, **kwargs)
        try:
            if getattr(panel, '_background_path', '') or load_ext_settings().get('default_cover_dismissed'):
                return
            roots = (getattr(sys, '_MEIPASS', None), os.path.dirname(os.path.abspath(__file__)),
                     os.path.join(os.path.dirname(sys.executable), '_internal'))
            cover = next((os.path.join(root, 'default_cover.jpg') for root in roots
                          if root and os.path.isfile(os.path.join(root, 'default_cover.jpg'))), None)
            if not cover:
                return
            check = panel.background_check
            slider = panel.background_strength_slider
            strength = slider.value() if check.isChecked() else 35
            panel._background_path = cover
            slider.setValue(strength)
            check.setChecked(True)
            panel.panel_background.set_background(cover, True, strength)
        except Exception as exc:
            log('初始化默认封面失败', exc=exc)

    panel_cls.__init__ = init_with_cover
    panel_cls._ext_default_cover_patched = True


_FRONTEND_THEMES = {
    'starlight': ('八芒星 · 暗夜封面', 'STARLIGHT PALETTE'),
    'studio': ('Lyric Studio · 深林', 'LYRIC STUDIO'),
    'classic': ('Classic · 玫瑰暗色', 'CLASSIC PALETTE'),
    'custom': ('自定义配色', 'CUSTOM PALETTE'),
}
_STARLIGHT_PALETTE = dict(bg='#0C0018', surface='#170D28', accent='#C888B4', text='#F4EEF9')
_CUSTOM_PALETTE_DEFAULT = dict(_STARLIGHT_PALETTE, bg='#0E061B', surface='#180E2B')
_INTERFACE_TOOLTIP = '界面 · 配色方案、缩放、背景与显示'


def _frontend_theme_id(value):
    key = str(value or '').strip().lower()
    return key if key in _FRONTEND_THEMES else 'starlight'


def _validated_custom_palette(values):
    values = values if isinstance(values, dict) else {}
    return {k: v.upper() if isinstance(v, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', v) else default
            for k, default in _CUSTOM_PALETTE_DEFAULT.items() for v in (values.get(k),)}


def _palette_ink(color):
    rgb = (color.redF(), color.greenF(), color.blueF())
    luminance = sum(w * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
                    for w, v in zip((0.2126, 0.7152, 0.0722), rgb))
    return '#000000' if luminance > 0.179 else '#FFFFFF'


def _frontend_colors(palette):
    color = _qt()['QtGui'].QColor
    result = _validated_custom_palette(palette)

    def mix(a, b, amount):
        x, y = color(a).getRgb(), color(b).getRgb()
        return color(*(round(i + (j - i) * amount) for i, j in zip(x[:3], y[:3]))).name()

    bg, card, accent, text = (result[k] for k in ('bg', 'surface', 'accent', 'text'))
    blush = '#E3A7B3' if accent == '#C888B4' else mix(accent, text, .32)
    result.update(rose=blush, muted=mix(card, text, .72), faint=mix(card, text, .51),
                  border=mix(card, accent, .31), field=mix(bg, card, .45),
                  button=mix(card, accent, .12), hover=mix(card, accent, .23),
                  track=mix(card, text, .19), thumb=mix(card, accent, .60),
                  pressed=mix(accent, bg, .15), ink=_palette_ink(color(accent)),
                  light_ink=_palette_ink(color(blush)), dark_ink=_palette_ink(color(mix(accent, bg, .15))),
                  halo=mix(accent, '#AB78FF', .38), nebula=mix(card, accent, .18),
                  vinyl=mix(bg, '#070610', .55))
    for key, alpha in (('bg', 190), ('surface', 222), ('accent', 95)):
        r, g, b, _ = color(result[key]).getRgb()
        result[key + '_glass'] = f'rgba({r},{g},{b},{alpha})'
    return result


def _build_palette_qss(palette_dict):
    """Override the Studio component colours without changing its layout metrics."""
    return """
QWidget { color:%(text)s; }
QWidget#controlRoot { background:%(bg)s; }
QFrame#panelTitleBar, QFrame#panelTitleBar[h95f7ModernGlass="true"][h95f4Palette="studio"][h95f6ModernGlass="true"] {
    background:%(bg_glass)s; border:none; border-bottom:1px solid %(border)s;
}
QLabel#windowTitleText, QLabel#heroTrackTitle, QLabel#workspaceTitle,
QFrame#settingsCard QLabel#cardTitle, QFrame#h80StudioStageHost QLabel#h74PreviewTitle { color:%(text)s; }
QLabel#windowTitleBuild, QLabel#heroBrand, QLabel#workspaceKicker, QLabel#inspectorValue,
QLabel#h74MetricValue, QFrame#h80StudioStageHost QLabel#h74PreviewEyebrow { color:%(rose)s; }
QLabel#heroEyebrow, QLabel#heroTrackDetail, QLabel#workspaceDescription, QLabel#inspectorLabel,
QLabel#fieldLabel, QLabel#trackDetail, QLabel#contextLabel, QLabel#statusLine, QLabel#footerHint,
QLabel#freeNotice, QFrame#settingsCard QLabel#sectionTitle { color:%(muted)s; }
QFrame#heroCard { background:transparent; border:1px solid %(accent_glass)s; border-radius:18px; }
QLabel#heroBrandIcon, QLabel#heroStatusBadge { color:%(rose)s; background:%(button)s; border-color:%(border)s; }
QFrame#topNav { background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 %(surface_glass)s,stop:1 %(bg_glass)s);
    border:1px solid %(border)s; border-radius:13px; }
QFrame#h78NavIndicator { background:%(hover)s; border:1px solid %(thumb)s; }
QPushButton#navButton, QPushButton#h89SectionTab, QPushButton#h88SectionChip {
    background:transparent; color:%(muted)s; border-color:transparent;
}
QPushButton#navButton:hover, QPushButton#h89SectionTab:hover, QPushButton#h88SectionChip:hover {
    background:%(button)s; color:%(text)s;
}
QPushButton#navButton:checked { color:%(text)s; background:transparent; }
QPushButton#h89SectionTab:checked, QPushButton#h88SectionChip:checked {
    background:%(button)s; color:%(rose)s; border-bottom:2px solid %(accent)s;
}
QFrame#h78WorkspaceMark { background:%(accent)s; }
QFrame#settingsCard, QFrame#h80StudioStageHost, QFrame#contextStrip {
    background:%(surface_glass)s; border:1px solid %(border)s; border-radius:13px;
}
QFrame#settingsCard[h89Focus="true"] { background:%(surface_glass)s; border-color:%(accent)s; }
QFrame#h77RowDivider, QFrame#h77PopupDivider { background:%(border)s; }
QCheckBox, QRadioButton { color:%(text)s; background:transparent; }
QPushButton, QPushButton#secondaryAction, QPushButton#compactButton,
QToolButton#h88PreviewSizeButton, QToolButton#h89PreviewRailButton, QToolButton#r23TitlePreviewButton {
    color:%(text)s; background:%(button)s; border:1px solid %(border)s; border-radius:8px;
}
QPushButton:hover, QPushButton#compactButton:hover, QPushButton#secondaryAction:hover,
QToolButton#h88PreviewSizeButton:hover, QToolButton#h89PreviewRailButton:hover {
    color:%(text)s; background:%(hover)s; border-color:%(accent)s;
}
QPushButton:pressed { background:%(field)s; }
QPushButton:focus, QToolButton:focus, QCheckBox:focus { border-color:%(accent)s; outline:none; }
QPushButton#primaryAction { background:%(accent)s; color:%(ink)s; border-color:%(rose)s; }
QPushButton#primaryAction:hover { background:%(rose)s; color:%(light_ink)s; }
QPushButton#primaryAction:pressed { background:%(pressed)s; color:%(dark_ink)s; }
QPushButton:disabled, QPushButton#primaryAction:disabled, QPushButton#secondaryAction:disabled {
    color:%(faint)s; background:%(field)s; border-color:%(track)s;
}
QLineEdit#settingsFilter, QLineEdit#h74PreviewText, QFrame#settingsCard QComboBox,
QFrame#settingsCard QSpinBox, QFrame#settingsCard QDoubleSpinBox, QFrame#settingsCard QLineEdit,
QComboBox#h77PopupCombo, QTextEdit, QPlainTextEdit, QListWidget, QComboBox QAbstractItemView {
    background:%(field)s; color:%(text)s; border:1px solid %(border)s;
    selection-background-color:%(hover)s; selection-color:%(text)s;
}
QLineEdit#settingsFilter:focus, QFrame#settingsCard QComboBox:focus, QFrame#settingsCard QLineEdit:focus,
QFrame#settingsCard QSpinBox:focus, QFrame#settingsCard QDoubleSpinBox:focus { border-color:%(accent)s; }
QSlider::groove:horizontal, QFrame#settingsCard QSlider::groove:horizontal { background:%(track)s; }
QSlider::sub-page:horizontal, QFrame#settingsCard QSlider::sub-page:horizontal { background:%(accent)s; }
QSlider::handle:horizontal, QFrame#settingsCard QSlider::handle:horizontal { background:%(rose)s; border-color:%(thumb)s; }
QFrame#settingsCard QSlider::handle:horizontal:hover { background:%(text)s; }
QScrollBar:vertical, QScrollBar:horizontal { background:transparent; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background:%(thumb)s; border-radius:3px; }
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover { background:%(accent)s; }
QDialog#h77InterfacePopup, QToolTip { background:%(surface)s; color:%(text)s; border:1px solid %(border)s; }
QLabel#popupTitle, QLabel#h77PopupLabel { color:%(text)s; }
QLabel#h77PopupSection, QLabel#popupValue { color:%(rose)s; }
QLabel#popupHint { color:%(muted)s; }
""" % _frontend_colors(palette_dict)


def _patch_palette_painters(g):
    ambient = g.get('H79HeroAmbient')
    progress = g.get('H87HeroProgress')
    old_record = getattr(ambient, 'paintEvent', None)
    old_progress = getattr(progress, 'paintEvent', None)
    old_background = g.get('_H95F2_BG_PAINT_PRE')

    def background_paint(view, event):
        colors = getattr(view, '_ext_frontend_colors', None)
        if not colors:
            return old_background(view, event)
        # Keep the host's scaled artwork cache, blur and micro-grain.
        image = getattr(view, '_background_pixmap', None)
        visible = getattr(view, '_background_enabled', False) and image is not None and not image.isNull()
        if visible:
            old_background(view, event)
        gui = _qt()['QtGui']
        p = gui.QPainter(view)
        try:
            tint = gui.QColor(colors['bg'])
            if visible:
                tint.setAlpha(46)
            p.fillRect(view.rect(), tint)
            p.fillRect(0, 0, 3, view.height(), gui.QColor(colors['accent']))
        finally:
            p.end()

    def record_paint(view, event):
        colors = getattr(getattr(view, '_panel', None), '_ext_frontend_colors', None)
        if not colors:
            return old_record(view, event)
        qt = _qt()
        gui, core, flags = qt['QtGui'], qt['QtCore'], qt['Qt']
        g['_h87_prepare_ambient'](view)
        p = gui.QPainter(view)
        try:
            p.setRenderHint(gui.QPainter.Antialiasing)
            p.setRenderHint(gui.QPainter.SmoothPixmapTransform)
            rect = core.QRectF(view.rect())
            path = gui.QPainterPath()
            path.addRoundedRect(rect, 18, 18)
            p.setClipPath(path)
            grad = gui.QLinearGradient(rect.topLeft(), rect.bottomRight())
            for pos, key in ((0, 'nebula'), (.52, 'surface'), (1, 'bg')):
                grad.setColorAt(pos, gui.QColor(colors[key]))
            p.fillRect(rect, grad)
            radius = max(32., min(66., (rect.height() - 18.) * .46))
            center = core.QPointF(rect.right() - max(radius + 18., 58.), rect.center().y() + 2.)
            glow = gui.QRadialGradient(center, radius * 2.35)
            for pos, opacity in ((0, 116), (.46, 65), (1, 0)):
                light = gui.QColor(colors['halo'])
                light.setAlpha(opacity)
                glow.setColorAt(pos, light)
            p.fillRect(rect, glow)
            p.setBrush(gui.QColor(colors['vinyl']))
            p.setPen(gui.QPen(gui.QColor(colors['thumb']), 1.0))
            p.drawEllipse(center, radius, radius)
            started = getattr(view, '_h87_cover_started', 0.) or 0.
            fade = 1.
            if started:
                t = (time.monotonic() - started) * 1000 / max(1, g['H87_COVER_FADE_MS'])
                fade = 1. - (1. - min(1., max(0., t))) ** 3
                if t >= 1.:
                    view._h87_cover_started = 0.
                    view._h87_prev_cover = gui.QPixmap()
            angle = float(getattr(view, '_h87_angle', 0.) or 0.)
            for attr, opacity in (('_h87_prev_cover', 1. - fade), ('_h87_cover', fade)):
                cover = getattr(view, attr, None)
                if cover is not None and opacity > 0:
                    g['_h87_draw_record_cover'](p, cover, center, radius * .88, angle, opacity)
            p.setBrush(flags.NoBrush)
            groove = gui.QColor(colors['rose'])
            for frac in (.48, .58, .68, .78, .88, .92, .96):
                groove.setAlpha(24 if frac < .9 else 60)
                p.setPen(gui.QPen(groove, 1.))
                p.drawEllipse(center, radius * frac, radius * frac)
            p.setPen(flags.NoPen)
            for frac, key in ((.17, 'accent'), (.12, 'rose'), (.055, 'vinyl')):
                p.setBrush(gui.QColor(colors[key]))
                p.drawEllipse(center, radius * frac, radius * frac)
        finally:
            p.end()

    def progress_paint(view, event):
        colors = getattr(view._panel, '_ext_frontend_colors', None)
        if not colors:
            return old_progress(view, event)
        qt = _qt()
        gui = qt['QtGui']
        p = gui.QPainter(view)
        try:
            p.setRenderHint(gui.QPainter.Antialiasing)
            p.setPen(qt['Qt'].NoPen)
            rect = qt['QtCore'].QRectF(0., 3., max(1., view.width()), 2.)
            p.setBrush(gui.QColor(colors['track']))
            p.drawRoundedRect(rect, 1., 1.)
            if view._known and view._ratio > 0:
                rect.setWidth(max(2., rect.width() * view._ratio))
                grad = gui.QLinearGradient(rect.topLeft(), rect.topRight())
                grad.setColorAt(0, gui.QColor(colors['accent']))
                grad.setColorAt(1, gui.QColor(colors['rose']))
                p.setBrush(gui.QBrush(grad))
                p.drawRoundedRect(rect, 1., 1.)
        finally:
            p.end()

    if callable(old_background):
        g['_H95F2_BG_PAINT_PRE'] = background_paint
    if callable(old_record) and callable(g.get('_h87_prepare_ambient')) and callable(g.get('_h87_draw_record_cover')):
        g['_h87_ambient_paint'] = ambient.paintEvent = record_paint
    if callable(old_progress):
        progress.paintEvent = progress_paint


def _install_palette_editor(panel, dlg, g, preview):
    qt = _qt()
    widgets, core, color = qt['QtWidgets'], qt['QtCore'], qt['QtGui'].QColor
    layout = dlg.layout()
    section = widgets.QLabel('配色方案', dlg)
    section.setObjectName('h77PopupSection')
    combo = widgets.QComboBox(dlg)
    combo.setObjectName('h77PopupCombo')
    combo.setToolTip('调整控制面板与唱片区配色，不改变桌面歌词。')
    for key, (name, _) in _FRONTEND_THEMES.items():
        combo.addItem(name, key)
    combo.setCurrentIndex(combo.findData(g['_h87_frontend_theme'](panel)))
    panel.h87_frontend_combo = combo
    row = widgets.QHBoxLayout()
    row.addWidget(section)
    row.addStretch()
    row.addWidget(combo)
    layout.insertLayout(2, row)
    editor = widgets.QFrame(dlg)
    grid = widgets.QGridLayout(editor)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setSpacing(6)
    layout.insertWidget(3, editor)
    layout.insertWidget(4, g['_h77_popup_divider'](dlg))
    buttons = {}

    def refresh_swatches():
        for key, button in buttons.items():
            value = panel._ext_custom_palette[key]
            button.setText(value)
            button.setStyleSheet(
                'QPushButton {background:%s; color:%s; border:1px solid rgba(160,150,175,130);'
                'border-radius:6px; padding:5px; font-weight:600;}'
                'QPushButton:hover {border-color:#E3A7B3;}' % (value, _palette_ink(color(value))))

    def resize_popup():
        editor.setVisible(combo.currentData() == 'custom')
        layout.activate()
        dlg.adjustSize()
        anchor = getattr(getattr(panel, 'window_title_bar', None), 'background_btn', None)
        if anchor is None:
            return
        point = anchor.mapToGlobal(core.QPoint(anchor.width(), anchor.height() + 5))
        screen = widgets.QApplication.screenAt(point) or widgets.QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry().adjusted(5, 5, -5, -5)
        pos = core.QPoint(max(area.left(), min(point.x(), area.right()) - dlg.width()),
                          max(area.top(), min(point.y(), area.bottom() - dlg.height())))
        motion = getattr(dlg, '_h76_popup_move_anim', None)
        if motion is not None and motion.state() == core.QAbstractAnimation.Running:
            motion.setEndValue(pos)
        else:
            dlg.move(pos)

    def commit(palette):
        panel._ext_custom_palette = _validated_custom_palette(palette)
        g['_h87_apply_frontend_theme'](panel, 'custom', True)
        refresh_swatches()

    def choose(key):
        # A Qt.Popup otherwise closes itself (WA_DeleteOnClose) when the picker takes focus.
        dlg.hide()
        picker = widgets.QColorDialog(color(panel._ext_custom_palette[key]), panel)
        picker.setWindowTitle('自定义配色')
        picker.setOption(widgets.QColorDialog.DontUseNativeDialog, True)
        timer = core.QTimer(picker)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: preview(panel, dict(panel._ext_custom_palette,
                                                          **{key: picker.currentColor().name()})))

        def changed(_color):
            if not timer.isActive():
                timer.start(80)

        picker.currentColorChanged.connect(changed)
        try:
            accepted = picker.exec_() == widgets.QDialog.Accepted
            timer.stop()
            if accepted:
                commit(dict(panel._ext_custom_palette, **{key: picker.selectedColor().name()}))
            else:
                preview(panel, panel._ext_custom_palette)
        finally:
            picker.deleteLater()
            if panel.isVisible():
                dlg.show()
                resize_popup()

    for i, (key, label) in enumerate((('bg', '主背景色'), ('surface', '卡片底色'),
                                      ('accent', '主题强调色'), ('text', '主要文字色'))):
        r, col = divmod(i, 2)
        button = widgets.QPushButton(editor)
        button.setToolTip('选择' + label)
        button.clicked.connect(lambda checked=False, k=key: choose(k))
        buttons[key] = button
        grid.addWidget(widgets.QLabel(label, editor), r, col * 2)
        grid.addWidget(button, r, col * 2 + 1)
    reset = widgets.QPushButton('恢复封面默认', editor)
    reset.clicked.connect(lambda: commit(_STARLIGHT_PALETTE))
    grid.addWidget(reset, 2, 0, 1, 4)
    refresh_swatches()

    def switch(_index):
        g['_h87_apply_frontend_theme'](panel, combo.currentData(), True)
        resize_popup()

    combo.currentIndexChanged.connect(switch)
    # Host H95F3 tries to update the tooltip on future layout passes.
    def forget_combo():
        if getattr(panel, 'h87_frontend_combo', None) is combo:
            panel.h87_frontend_combo = None

    dlg.destroyed.connect(forget_combo)
    resize_popup()


def _patch_frontend_theme_and_shell(module_globals):
    g = module_globals
    panel_type = g.get('ControlPanel')
    if panel_type is None or g.get('_ext_frontend_shell_patched'):
        return
    native_apply = g.get('_h87_apply_frontend_theme')
    native_scale = g.get('_r3_apply_scaled_active_theme')
    base_popup = g.get('_h87_interface_popup_pre')  # H77: scale and background only.
    g['H87_FRONTEND_DEFAULT'] = 'starlight'
    g['H95F3_LAYOUT_DEFAULT'] = g['H95F4_FRONTEND_DEFAULT'] = 'studio'

    # Older initializers are captured by reference. Keep their raw two-way theme
    # assignment from taking effect while the control panel is being constructed.
    initializing = {}

    def theme_of(panel):
        if id(panel) in initializing:
            return initializing[id(panel)]
        return _frontend_theme_id(getattr(panel, '_h87_frontend_theme', None))

    def read_settings():
        try:
            return g['load_all_config']().get('settings') or {}
        except Exception as exc:
            log('读取界面配色失败', exc=exc)
            return {}

    def persist(panel):
        try:
            data = g['load_all_config']()
            settings = data.setdefault('settings', {})
            values = dict(h87_frontend_theme=theme_of(panel),
                          ext_custom_palette=_validated_custom_palette(panel._ext_custom_palette),
                          h95f4_frontend_version='studio', h95f3_frontend_layout='studio')
            if any(settings.get(k) != v for k, v in values.items()):
                settings.update(values)
                g['_write_config_dict_atomic'](data)
        except Exception as exc:
            log('保存界面配色失败', exc=exc)

    def modern_shell(panel):
        panel._h95f3_frontend_layout = panel._h95f4_frontend_version = 'studio'
        for name in ('h95f3_layout_card', 'h95f4_legacy_header', 'h95f4_frontend_combo'):
            widget = getattr(panel, name, None)
            if widget is not None:
                widget.setProperty('h75SearchIgnore', True)
                widget.hide()
        bar = getattr(panel, 'window_title_bar', None)
        if getattr(bar, 'build', None) is not None:
            bar.build.setText('v' + PROJECT_RELEASE_VERSION)
            bar.build.setToolTip(_FRONTEND_THEMES[theme_of(panel)][0])
        if getattr(bar, 'background_btn', None) is not None:
            bar.background_btn.setToolTip(_INTERFACE_TOOLTIP)
        combo = getattr(panel, 'h87_frontend_combo', None)
        if combo is not None:
            combo.setToolTip('调整控制面板与唱片区配色，不改变桌面歌词。')

    def studio_only(original):
        @functools.wraps(original)
        def apply_studio(panel, mode=None, save=False):
            result = original(panel, 'studio', save)
            modern_shell(panel)
            return result
        return apply_studio

    for key in ('_h95f3_apply_layout', '_h95f4_apply_frontend'):
        if callable(g.get(key)):
            g[key] = studio_only(g[key])
    g['_h95f4_frontend_value'] = g['_h95f3_layout_value'] = lambda panel: 'studio'
    g['_h95f3_install_layout_card'] = g['_h95f4_install_legacy_header'] = lambda panel: None
    g['_h87_frontend_theme'] = theme_of
    _patch_palette_painters(g)

    def paint_colors(panel, colors):
        panel._ext_frontend_colors = colors
        bg = getattr(panel, 'panel_background', None)
        if bg is not None:
            bg._ext_frontend_colors = colors
            bg.update()
        for key in ('h79_hero_ambient', 'h87_hero_progress'):
            widget = getattr(panel, key, None)
            if widget is not None:
                widget.update()

    def preview(panel, palette):
        # Build from the unscaled baseline on every pass, never from the last scaled QSS.
        base = getattr(panel, '_h87_base_stylesheet', None)
        if base is None:
            base = getattr(panel, '_default_stylesheet', '') or ''
        layers = ('STUDIO_QSS', 'H88_STUDIO_QSS', 'H89_STUDIO_QSS', 'H95F3_LAYOUT_QSS',
                  'H95F4_QSS', 'H95F4F2_QSS', 'H95F4F3_CHROME_QSS', 'H95F6_MODERN_GLASS_QSS',
                  'H95F7_MODERN_GLASS_QSS', 'R23_QSS')
        css = base + ''.join(g.get(key) or '' for key in layers) + _build_palette_qss(palette)
        panel._r3_unscaled_theme_stylesheet = css
        scale = g.get('_r3_scale_stylesheet')
        if callable(scale):
            css = scale(css, float(getattr(panel, '_h12_ui_scale_pct', 100) or 100) / 100.)
        paint_colors(panel, _frontend_colors(palette))
        if panel.styleSheet() != css:
            panel.setStyleSheet(css)

    def apply(panel, theme=None, save=False):
        selected = initializing.get(id(panel)) or _frontend_theme_id(theme if theme is not None else theme_of(panel))
        if not hasattr(panel, '_ext_custom_palette'):
            panel._ext_custom_palette = _validated_custom_palette(read_settings().get('ext_custom_palette'))
        panel._h87_frontend_theme = selected
        if selected in ('custom', 'starlight'):
            preview(panel, panel._ext_custom_palette if selected == 'custom' else _STARLIGHT_PALETTE)
            if hasattr(panel, 'main_tabs') and callable(g.get('_h78_move_nav_indicator')):
                g['QTimer'].singleShot(0, lambda: g['_h78_move_nav_indicator'](panel, panel.main_tabs.currentIndex(), False))
            if callable(g.get('_h87_refresh_page_snapshot')):
                g['_h87_refresh_page_snapshot'](panel)
        else:
            paint_colors(panel, None)
            if callable(native_apply):
                native_apply(panel, selected, False)
        modern_shell(panel)
        if save:
            persist(panel)
        return selected

    def restore(panel):
        settings = read_settings()
        panel._ext_custom_palette = _validated_custom_palette(settings.get('ext_custom_palette'))
        apply(panel, _frontend_theme_id(settings.get('h87_frontend_theme')))
        return True

    def scaled_theme(panel):
        if not hasattr(panel, '_h87_frontend_theme'):
            return
        if theme_of(panel) in ('studio', 'classic') and callable(native_scale):
            result = native_scale(panel)
            modern_shell(panel)
            return result
        apply(panel, theme_of(panel))

    g['_h87_apply_frontend_theme'] = apply
    g['_h93_restore_persisted_frontend_theme'] = restore
    g['_r3_apply_scaled_active_theme'] = scaled_theme

    # H88 saved H87's initializer by reference. Intercept its one hard-coded initial
    # theme selection, retaining the host artwork workers, progress widget and timers.
    old_h87 = g.get('_h87_control_init')
    if callable(old_h87):
        @functools.wraps(old_h87)
        def init_h87(panel, *args, **kwargs):
            initializing[id(panel)] = _frontend_theme_id(read_settings().get('h87_frontend_theme'))
            try:
                return old_h87(panel, *args, **kwargs)
            finally:
                initializing.pop(id(panel), None)

        if g.get('_h88_control_init_pre') is old_h87:
            g['_h88_control_init_pre'] = init_h87
        g['_h87_control_init'] = init_h87

    original_save = g.get('save_all_config')
    if callable(original_save):
        @functools.wraps(original_save)
        def save_all_config(panel, *args, **kwargs):
            result = original_save(panel, *args, **kwargs)
            if hasattr(panel, '_ext_custom_palette'):
                persist(panel)
            return result
        g['save_all_config'] = save_all_config

    def show_popup(panel):
        try:
            base_popup(panel)
            dlg = getattr(panel, '_h73_background_popup', None)
            if dlg is not None and not dlg.property('extPaletteInstalled'):
                dlg.setProperty('extPaletteInstalled', True)
                _install_palette_editor(panel, dlg, g, preview)
        except Exception as exc:
            log('界面配色面板安装失败', exc=exc)

    if callable(base_popup):
        for name in ('_h77_show_interface_popup', '_h87_show_interface_popup',
                     '_h95f3_show_interface_popup', '_h95f4_show_interface_popup'):
            g[name] = show_popup
        panel_type._h73_show_background_popup = show_popup

    original_init = panel_type.__init__

    @functools.wraps(original_init)
    def init(panel, *args, **kwargs):
        # Migrate before H95F3 reads the legacy flag and changes the hero height.
        try:
            data = g['load_all_config']()
            settings = data.get('settings') or {}
            if any(str(settings.get(k)).lower() == 'legacy'
                   for k in ('h95f3_frontend_layout', 'h95f4_frontend_version')):
                settings.update(h95f3_frontend_layout='studio', h95f4_frontend_version='studio')
                g['_write_config_dict_atomic'](data)
        except Exception as exc:
            log('新版布局配置迁移失败', exc=exc)
        original_init(panel, *args, **kwargs)
        try:
            if callable(base_popup):
                panel._h73_show_background_popup = lambda: show_popup(panel)
            restore(panel)
        except Exception as exc:
            log('启动配色恢复失败', exc=exc)

    panel_type.__init__ = init
    g['_ext_frontend_shell_patched'] = True


# Desktop lyric capture protection. Never change the host's saved output mode.
def _screenshot_options(raw):
    value = raw.get('enabled') if isinstance(raw, dict) else None
    return {'enabled': value if isinstance(value, bool) else True}


def screenshot_auto_hide_cfg():
    return _screenshot_options(_load_raw_settings().get('screenshot_auto_hide'))


def save_screenshot_auto_hide_cfg(enabled=True):
    saved = save_ext_settings({'screenshot_auto_hide': {'enabled': bool(enabled)}})
    return _screenshot_options(saved['screenshot_auto_hide'])


def _screenshot_affinity(window, exclude):
    if os.name != 'nt' or sys.getwindowsversion().build < 19041:
        return False
    try:
        import ctypes
        hwnd = int(window.winId())
        return bool(hwnd and ctypes.windll.user32.SetWindowDisplayAffinity(
            ctypes.c_void_p(hwnd), 0x11 if exclude else 0))
    except (AttributeError, OSError, RuntimeError, ValueError):
        return False


_CAPTURE_ONLY = frozenset((
    'screenclippinghost.exe', 'qqscreenshot.exe', 'qqscreencapture.exe',
    'wechatscreenshot.exe', 'screencapture.exe', 'screenshot.exe',
))
_CAPTURE_TOOLS = _CAPTURE_ONLY | frozenset((
    'snippingtool.exe', 'snipaste.exe', 'pixpin.exe',
    'sharex.exe', 'fscapture.exe', 'greenshot.exe', 'flameshot.exe', 'lightshot.exe',
    'picpick.exe',
))
_CAPTURE_CHAT = frozenset((
    'qq.exe', 'tim.exe', 'wechat.exe', 'weixin.exe', 'wxwork.exe', 'wecom.exe',
    'dingtalk.exe', 'feishu.exe', 'lark.exe',
))
_CAPTURE_CLASS = re.compile(
    r'screenshot|screencapture|screenclip|screengrab|snippingoverlay|'
    r'captureoverlay|capturemask|regioncapture|snapshotwnd|snapperwindow', re.I)


def _is_screenshot_overlay(process, cls, fullscreen, titled, style, ex_style, foreground):
    """A process name or a fullscreen window on its own is insufficient."""
    name = process.casefold()
    if name not in _CAPTURE_TOOLS and name not in _CAPTURE_CHAT:
        return False
    topmost = bool(ex_style & 0x00000008)
    if not foreground and not topmost:
        return False
    explicit = bool(_CAPTURE_CLASS.search(cls))
    # QQNT's DirectUI/Qt selection overlay can retain WS_CAPTION.
    if name in _CAPTURE_ONLY:
        return fullscreen or explicit or (foreground and not titled)
    if (style & 0x00C00000) == 0x00C00000:  # WS_CAPTION, including maximized editors
        return False
    if name in _CAPTURE_CHAT:
        # Chat, calls and video players can also be fullscreen. Only accept a
        # capture-specific class or an untitled topmost tool overlay.
        return explicit or (fullscreen and not titled and topmost
                            and bool(ex_style & 0x00000080)  # WS_EX_TOOLWINDOW
                            and not re.search(r'video|player|call|meeting|chat|chrome_widget', cls, re.I))
    if name == 'snippingtool.exe':
        return fullscreen and (not titled or explicit)
    return fullscreen and (not titled or explicit or topmost)


@functools.lru_cache(maxsize=64)
def _screenshot_process(pid, time_bucket):
    """Bound the lifetime of cached identities in case Windows reuses the PID."""
    import ctypes
    from ctypes import wintypes as w
    kernel = ctypes.windll.kernel32
    # Indexing creates a private function object, leaving the host's ctypes signatures alone.
    open_process = kernel['OpenProcess']
    open_process.restype = w.HANDLE
    handle = open_process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ''
    try:
        path = ctypes.create_unicode_buffer(1024)
        size = w.DWORD(len(path))
        if kernel.QueryFullProcessImageNameW(w.HANDLE(handle), 0, path, ctypes.byref(size)):
            return os.path.basename(path.value).casefold()
        return ''
    finally:
        kernel.CloseHandle(w.HANDLE(handle))


class _ScreenshotDetector:
    """Poll only the foreground and a bounded prefix of topmost windows."""
    def __init__(self):
        import ctypes
        from ctypes import wintypes as w

        class MonitorInfo(ctypes.Structure):
            _fields_ = [('size', w.DWORD), ('monitor', w.RECT), ('work', w.RECT), ('flags', w.DWORD)]

        self.api = _splayer_ai_load_win32()
        self.user = ctypes.windll.user32
        self.foreground = self.user['GetForegroundWindow']
        self.first = self.user['GetTopWindow']
        self.monitor = self.user['MonitorFromWindow']
        self.foreground.restype = self.first.restype = self.monitor.restype = w.HANDLE
        self.info = MonitorInfo()
        self.info.size = ctypes.sizeof(self.info)
        self.pid = w.DWORD()
        self.rect = w.RECT()
        self.cls = ctypes.create_unicode_buffer(256)
        self.cloaked = w.DWORD()

    def _matches(self, hwnd, foreground, bucket):
        import ctypes
        api = self.api
        if not hwnd or not api.visible(hwnd) or api.iconic(hwnd):
            return False
        if not api.get_pid(hwnd, ctypes.byref(self.pid)) or self.pid.value == os.getpid():
            return False
        process = _screenshot_process(self.pid.value, bucket)
        if process not in _CAPTURE_TOOLS and process not in _CAPTURE_CHAT:
            return False
        if api.dwm_get and api.dwm_get(hwnd, 14, ctypes.byref(self.cloaked), 4) == 0 and self.cloaked.value:
            return False  # DWMWA_CLOAKED
        if not api.get_class(hwnd, self.cls, len(self.cls)) or not api.get_rect(hwnd, ctypes.byref(self.rect)):
            return False
        handle = ctypes.c_void_p(hwnd)
        mon = self.monitor(handle, 2)
        if not mon or not self.user.GetMonitorInfoW(ctypes.c_void_p(mon), ctypes.byref(self.info)):
            return False
        rect, screen = self.rect, self.info.monitor
        full = (rect.left <= screen.left + 3 and rect.top <= screen.top + 3
                and rect.right >= screen.right - 3 and rect.bottom >= screen.bottom - 3)
        return _is_screenshot_overlay(process, self.cls.value, full,
                                      self.user.GetWindowTextLengthW(handle) > 0,
                                      api.get_style(hwnd, -16), api.get_style(hwnd, -20), foreground)

    def overlay(self, now):
        if not self.api:
            return False
        bucket = int(now // 5)
        foreground = self.foreground()
        if self._matches(foreground, True, bucket):
            return True
        # Some tools intentionally create a non-activating selection overlay.
        hwnd = self.first(None)
        for _ in range(24):
            if not hwnd or not self.api.get_style(hwnd, -20) & 8:
                break
            if hwnd != foreground and self._matches(hwnd, False, bucket):
                return True
            hwnd = self.api.get_window(hwnd, 2)  # GW_HWNDNEXT
        return False


class _ScreenshotGuard:
    """All state transitions, including deferred shows, run on the panel's Qt thread."""
    def __init__(self, panel, host):
        self.panel = _weak(panel)
        self.host = host
        self.enabled = self.active = self.closed = False
        self.hidden = self.pending = self.cancelled = False
        self.until = 0.0
        self.timer = self.detector = None
        self.affinity_ok = None

    def apply_affinity(self):
        panel = _deref(self.panel)
        if panel is not None and self.enabled and not self.closed:
            ok = _screenshot_affinity(panel.lyric_window, True)
            if not ok and self.affinity_ok is not False:
                log('截屏捕获排除不可用，保留截屏临时隐藏')
            self.affinity_ok = ok

    def enable(self, enabled):
        panel = _deref(self.panel)
        if self.closed or panel is None or self.enabled == enabled:
            return
        self.enabled = enabled
        if not enabled:
            if self.timer is not None:
                self.timer.stop()
            self.finish()
            if getattr(panel, '_h13_window_mode', 'normal') != 'exclude':
                _screenshot_affinity(panel.lyric_window, False)
            self.affinity_ok = None
            return
        self.apply_affinity()
        if os.name != 'nt':
            return
        if self.timer is None:
            self.detector = _ScreenshotDetector()
            self.timer = self.host['QTimer'](panel)
            self.timer.setInterval(125)
            self.timer.timeout.connect(_safe_slot(self.poll))
        self.timer.start()
        self.poll()

    def shutdown(self):
        self.closed = True
        self.enabled = self.active = self.hidden = self.pending = False
        if self.timer is not None:
            self.timer.stop()

    def poll(self):
        if not self.enabled or self.closed:
            return
        now = time.monotonic()
        key = bool(self.detector.user.GetAsyncKeyState(0x2C) & 0x8001)
        try:
            overlay = self.detector.overlay(now)
        except (OSError, AttributeError, ValueError):
            overlay = False
        self.observe(now, overlay, key)

    def observe(self, now, overlay, print_screen=False):
        panel = _deref(self.panel)
        if panel is None or getattr(panel, '_quitting', False):
            self.shutdown()
            return
        if not self.enabled or self.closed:
            return
        if print_screen:
            self.until = max(self.until, now + 0.70)
        if overlay:
            self.until = max(self.until, now + 0.25)
        if now >= self.until:
            self.finish()
            return
        self.active = True
        window = panel.lyric_window
        if window.isVisible():
            self.hidden = not self.cancelled
            window.hide()

    def cancel(self):
        # The original stop can itself cause a refresh. Ignore those shows too.
        self.cancelled = self.active
        self.hidden = self.pending = False

    def defer_show(self):
        if not self.active:
            return False
        if not self.cancelled:
            self.pending = True
        return True

    def finish(self):
        panel = _deref(self.panel)
        restore = (self.active and not self.cancelled and not self.closed and panel is not None
                   and not getattr(panel, '_quitting', False)
                   and (self.pending or (self.hidden and getattr(panel, '_is_started', False))))
        self.active = self.hidden = self.pending = self.cancelled = False
        self.until = 0.0
        if restore:
            window = panel.lyric_window
            window.show()
            self.apply_affinity()
            topmost = self.host.get('_h85_set_topmost')
            if callable(topmost):
                _SPLAYER_TOPMOST_COOLDOWN.pop(int(window.winId()), None)
                topmost(window, 'screenshot-end')


def _install_screenshot_checkbox(panel, guard):
    for name in ('h75_output_mode_combo', 'h12_capture_combo'):
        combo = getattr(panel, name, None)
        if combo is None:
            continue
        card = combo.parentWidget()
        layout = card.layout() if card is not None else None
        if layout is None or not hasattr(layout, 'insertWidget'):
            continue
        # H75 uses a nested horizontal field row inside the vertical settings card.
        row, index = _layout_slot(combo)
        if row is not layout:
            index = next((i for i in range(layout.count()) if layout.itemAt(i).layout() is row), -1)
        if index < 0:
            continue
        check = _qt()['QtWidgets'].QCheckBox('截屏自动关词', card)
        check.setToolTip('截屏时自动临时隐藏桌面歌词并排除截图画面，截屏结束后自动恢复。')
        check.setChecked(guard.enabled)
        layout.insertWidget(index + 1, check)
        panel._ext_screenshot_auto_hide_check = check
        cache = getattr(panel, '_h85_search_text_cache', None)
        if isinstance(cache, dict):
            cache.pop(id(card), None)

        def toggled(enabled):
            try:
                save_screenshot_auto_hide_cfg(enabled=enabled)
            except Exception as exc:
                blocked = check.blockSignals(True)
                try:
                    check.setChecked(guard.enabled)
                finally:
                    check.blockSignals(blocked)
                _settings_save_failed(panel, '截屏自动关词', exc)
                return
            guard.enable(bool(enabled))

        check.toggled.connect(_safe_slot(toggled))
        return True
    return False


def _patch_screenshot_auto_hide(module_globals):
    panel_cls = module_globals.get('ControlPanel')
    window_cls = module_globals.get('LyricWindow')
    if panel_cls is None or window_cls is None:
        return False
    if getattr(panel_cls, '_ext_screenshot_patched', False):
        return True

    init = panel_cls.__init__
    show = window_cls.show
    show_event = window_cls.showEvent
    stop = panel_cls.stop
    close = panel_cls.closeEvent

    @functools.wraps(init)
    def panel_init(panel, *args, **kwargs):
        init(panel, *args, **kwargs)
        try:
            guard = _ScreenshotGuard(panel, module_globals)
            panel._ext_screenshot_guard = panel.lyric_window._ext_screenshot_guard = guard
            panel.destroyed.connect(_safe_slot(guard.shutdown))
            guard.enable(screenshot_auto_hide_cfg()['enabled'])
            if not _install_screenshot_checkbox(panel, guard):
                log('未找到截屏自动关词设置位置')
        except Exception as exc:
            log('截屏自动关词初始化失败', exc=exc)

    @functools.wraps(show)
    def show_window(window, *args, **kwargs):
        guard = getattr(window, '_ext_screenshot_guard', None)
        if guard is not None and guard.defer_show():
            return
        return show(window, *args, **kwargs)

    @functools.wraps(show_event)
    def shown(window, event):
        result = show_event(window, event)
        guard = getattr(window, '_ext_screenshot_guard', None)
        if guard is not None:
            guard.apply_affinity()
            if guard.defer_show():  # Native visibility changes can bypass Python show().
                window.hide()
        return result

    @functools.wraps(stop)
    def stopped(panel, checked=False):
        guard = getattr(panel, '_ext_screenshot_guard', None)
        if guard is not None:
            guard.cancel()
        # QAction.triggered(bool) may supply a checked flag. The host takes no arguments.
        return stop(panel)

    @functools.wraps(close)
    def closed(panel, event):
        result = close(panel, event)
        guard = getattr(panel, '_ext_screenshot_guard', None)
        # A close-to-tray event is ignored and lyrics keep running.
        if guard is not None and (getattr(panel, '_quitting', False) or event.isAccepted()):
            guard.shutdown()
        return result

    exit_app = getattr(panel_cls, '_exit_app', None)
    if callable(exit_app):
        @functools.wraps(exit_app)
        def quitting(panel, checked=False):
            guard = getattr(panel, '_ext_screenshot_guard', None)
            if guard is not None:
                guard.shutdown()
            return exit_app(panel)

        panel_cls._exit_app = quitting

    def wrap_host(name, topmost=False):
        original = module_globals.get(name)
        if not callable(original):
            return

        @functools.wraps(original)
        def wrapped(*args, **kwargs):
            target = args[0] if args else kwargs.get('panel', kwargs.get('window'))
            guard = getattr(target, '_ext_screenshot_guard', None)
            if topmost and guard is not None and guard.active:
                return False
            result = original(*args, **kwargs)
            if not topmost and guard is not None:
                guard.apply_affinity()
            return result

        module_globals[name] = wrapped

    panel_cls.__init__, panel_cls.stop, panel_cls.closeEvent = panel_init, stopped, closed
    window_cls.show, window_cls.showEvent = show_window, shown
    wrap_host('_h12_set_capture')
    wrap_host('_h13_set_window_mode')
    wrap_host('_h85_set_topmost', topmost=True)
    wrap_host('_h85_topmost_tick', topmost=True)
    panel_cls._ext_screenshot_patched = True
    return True


PROJECT_RELEASE_VERSION = '2.0.0'
PROJECT_COMMUNITY_MANIFEST_URL = 'https://aiwuxian.cc/app/plugins/community_manifest.json'
PROJECT_COMMUNITY_API_BASE = 'https://aiwuxian.cc/app/api/community'
PROJECT_UPDATE_API_URL = 'https://aiwuxian.cc/app/pc_version.json'
PROJECT_RELEASES_PAGE_URL = 'https://aiwuxian.cc/app/'
PROJECT_FEEDBACK_PAGE_URL = 'https://aiwuxian.cc/app/#/feedback'
PROJECT_FEEDBACK_API_URL = 'https://aiwuxian.cc/app/api/feedback'
PROJECT_GITHUB_API_URL = 'https://api.github.com/repos/325pro/LimbusLyric-Plus/releases/latest'


def _project_version_key(value):
    match = re.search(r'(?i)(?<![\d.])v?(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?'
                      r'(?:[- ]?(beta|rc)(\d+))?(?![a-z0-9]|\.\d)', str(value or ''))
    if not match:
        return (0, 0, 0, 0, 0, 0)
    base = tuple(int(n or 0) for n in match.groups()[:4])
    stage, number = match.group(5), int(match.group(6) or 0)
    if not stage:
        return base + (1, 0)
    # Release candidates sort after betas and before the final release.
    return base + (0, number + (1_000_000 if stage.lower() == 'rc' else 0))


def _project_same_line_stable(remote_version, current_version):
    remote, current = map(_project_version_key, (remote_version, current_version))
    return (any(current) and current[4] == 0 and remote[4] == 1
            and remote[:4] == current[:4])


def _project_is_newer_release(remote_version, current_version):
    # Keep the existing total ordering for installer cleanup and stable clients.
    return (not _project_same_line_stable(remote_version, current_version)
            and _project_version_key(remote_version) > _project_version_key(current_version))


_PROJECT_UPDATE_IO_LOCK = threading.Lock()


def _cleanup_stale_update_installers(updates_dir, current_version=PROJECT_RELEASE_VERSION, max_age_days=7):
    """Only sweep regular files directly inside the dedicated installer cache."""
    removed = 0
    current = _project_version_key(current_version)
    cutoff = time.time() - max_age_days * 86400
    if not updates_dir or not _PROJECT_UPDATE_IO_LOCK.acquire(blocking=False):
        return 0
    try:
        if os.path.islink(updates_dir) or getattr(os.path, 'isjunction', lambda p: False)(updates_dir):
            return 0
        with os.scandir(updates_dir) as entries:
            for entry in entries:
                try:
                    name = entry.name.lower()
                    if not name.endswith(('.part', '.exe')) or not entry.is_file(follow_symlinks=False):
                        continue
                    if name.endswith('.exe'):
                        version = _project_version_key(name)
                        if not (any(version) and version <= current) and entry.stat(follow_symlinks=False).st_mtime >= cutoff:
                            continue
                    os.remove(entry.path)
                    removed += 1
                except OSError:
                    continue
    except OSError:
        pass
    finally:
        _PROJECT_UPDATE_IO_LOCK.release()
    if removed:
        log('更新安装包已清理', detail=f'删除 {removed} 个文件')
    return removed


def _project_creation_flags():
    """Launch the GUI executable directly, detached from any parent console."""
    if os.name != 'nt':
        return 0
    import subprocess
    return (getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            | getattr(subprocess, 'DETACHED_PROCESS', 0)
            | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0))


def _project_current_install_dir():
    """Identify the running onedir copy independently of write permissions."""
    if os.name != 'nt' or not getattr(sys, 'frozen', False) or not sys.executable:
        return ''
    try:
        directory = os.path.dirname(os.path.abspath(sys.executable))
        if (os.path.isfile(os.path.join(directory, 'LimbusLyric.exe'))
                and os.path.isdir(os.path.join(directory, '_internal'))):
            return directory
    except (OSError, ValueError):
        pass
    return ''


def _project_remember_install_dir():
    """Record the last launched copy for manual upgrades, including portable bundles."""
    directory = _project_current_install_dir()
    local = os.environ.get('LOCALAPPDATA')
    if not directory or not local:
        return
    path = os.path.join(local, 'LimbusLyric', 'last_install_dir.txt')
    try:
        _write_text_atomic(path, directory)
    except (OSError, ValueError) as exc:
        log('更新目录记录失败', exc=exc)


def _project_silent_update_dir():
    """Only update silently if the running installation is writable."""
    directory = _project_current_install_dir()
    if not directory:
        return ''
    import tempfile
    try:
        with tempfile.NamedTemporaryFile(dir=directory, prefix='.limbus-update-', delete=True):
            pass
        return directory
    except (OSError, ValueError):
        return ''


def _project_wizard_command(path):
    directory = _project_current_install_dir()
    return [path, f'/DIR={directory}'] if directory else [path]


def _project_installer_command(installer_path, install_dir=None):
    """Auto-detect by default. An explicit empty directory requests a bare wizard."""
    path = os.fspath(installer_path)
    if install_dir is None:
        install_dir = _project_silent_update_dir()
        if not install_dir:
            return _project_wizard_command(path)
    if not install_dir:
        return [path]
    return [path, '/SILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
            f'/DIR={install_dir}', '/LIMBUSAUTOUPDATE=1']


def _patch_project_downloads(g):
    from contextlib import contextmanager
    import subprocess

    original_launch = g.get('_h15_launch_installer')
    if callable(original_launch) and not getattr(original_launch, '_ext_project_update', False):
        @functools.wraps(original_launch)
        def launch_installer(panel, installer_path, candidate):
            path = os.path.abspath(str(installer_path or ''))
            if os.name != 'nt' or not path.lower().endswith('.exe') or not os.path.isfile(path):
                raise RuntimeError('安装器路径无效')
            cmd = _project_installer_command(path)
            # A write probe can change while the installer is downloading.
            # Never silently install when the confirmation promised a wizard.
            confirmed = candidate.get('_ext_confirmed_update_dir')
            if '/SILENT' in cmd and confirmed is not None and f'/DIR={confirmed}' not in cmd:
                cmd = _project_wizard_command(path)
            silent = '/SILENT' in cmd
            target = next((arg[5:] for arg in cmd[1:] if arg.startswith('/DIR=')), '')
            subprocess.Popen(cmd, cwd=os.path.dirname(path), close_fds=True,
                             creationflags=_project_creation_flags())
            log('H15更新安装器已启动', detail=(
                f'version={candidate.get("version") or ""} | path={path} | '
                f'sha256={candidate.get("installer_sha256") or ""} | '
                f'silent={silent} | target={target or "安装向导"}'))
            message = ('安装程序已启动，将在原目录静默更新，完成后自动重启提词器…'
                       if silent else '安装向导已启动，LimbusLyric 正在退出…')
            try:
                panel.h12_update_status.setPlainText(g['_h15_update_status'](candidate) + '\n\n' + message)
            finally:
                g['QTimer'].singleShot(250, panel._exit_app)

        launch_installer._ext_project_update = True
        g['_h15_launch_installer'] = launch_installer

    original_file = g.get('_h15_download_installer_file')
    if not callable(original_file) or getattr(original_file, '_ext_project_update', False):
        return

    def download_file(candidate, updates_dir, request_get=None, progress_cb=None):
        # Delegate URL, path, byte limits, SHA-256 and atomic publication to H15.
        # The generator resumes only after H15 has accepted and written each chunk.
        class ProgressResponse:
            def __init__(self, response):
                self.response = response

            def __getattr__(self, name):
                return getattr(self.response, name)

            def iter_content(self, chunk_size):
                total = int(self.response.headers.get('Content-Length') or 0)
                if total <= 0:
                    total = max(0, int((candidate or {}).get('installer_size') or 0))
                received = 0
                for chunk in self.response.iter_content(chunk_size=256 * 1024):
                    yield chunk
                    if chunk and progress_cb is not None:
                        received += len(chunk)
                        progress_cb(received, total)

        @contextmanager
        def get_with_progress(*args, **kwargs):
            getter = request_get or g['requests'].get
            with getter(*args, **kwargs) as response:
                yield ProgressResponse(response)

        with _PROJECT_UPDATE_IO_LOCK:
            return original_file(candidate, updates_dir, request_get=get_with_progress)

    download_file._ext_project_update = True
    g['_h15_download_installer_file'] = download_file

    original_verified = g.get('_h15_download_verified_installer')
    if callable(original_verified):
        @functools.wraps(original_verified)
        def download_verified(panel, candidate):
            if getattr(panel, '_h15_update_download_busy', False):
                return
            c = dict(candidate or {})
            if (os.name != 'nt' or not c.get('newer') or not g['_h15_https'](c.get('installer_url'))
                    or not g['_h15_digest'](c.get('installer_sha256'))):
                return original_verified(panel, candidate)
            box = g['QMessageBox']
            target_dir = _project_silent_update_dir()
            c['_ext_confirmed_update_dir'] = target_dir
            if target_dir:
                explanation = (f'SHA-256 校验成功后，将原地覆盖更新到当前文件夹：\n{target_dir}\n\n'
                               '不会新建文件夹，也不会弹出黑色命令窗口。更新期间主窗口会短暂关闭，'
                               '并显示带巴士图标的安装进度条，完成后自动重新启动提词器。')
            else:
                current_dir = _project_current_install_dir()
                explanation = ('SHA-256 校验成功后，提词器会关闭并打开安装向导，不会弹出黑色命令窗口。'
                               '请在向导中确认安装位置。')
                if current_dir:
                    explanation += f'\n\n建议使用当前文件夹（已预填）：\n{current_dir}'
            answer = box.question(
                panel, '下载并安装更新',
                f'将下载并校验 {c.get("version") or "新版本"} 的安装器。\n\n'
                f'{explanation}\n\n继续吗？',
                box.Yes | box.No, box.No)
            if answer != box.Yes or getattr(panel, '_h15_update_download_busy', False):
                return

            def progress(received, total):
                panel._h15_update_download_progress = (received, total)

            def work():
                try:
                    directory = os.path.join(g['_CONFIG_ROOT'], 'updates')
                    path, _, _ = g['_h15_download_installer_file'](c, directory, progress_cb=progress)
                    result = (True, path, c, '')
                except Exception as exc:
                    result = (False, '', c, f'更新下载失败：{exc}')
                finally:
                    panel._h15_update_download_progress = None
                panel._h15_update_download_result = result

            try:
                size = max(0, int(c.get('installer_size') or 0))
            except (TypeError, ValueError, OverflowError):
                size = 0  # H15 will reject malformed metadata in the worker.
            panel._h15_update_download_base = g['_h15_update_status'](c)
            progress(0, size)
            panel._h15_update_download_busy = True
            panel.h12_check_btn.setEnabled(False)
            panel.h12_download_btn.setEnabled(False)
            show_progress(panel)
            try:
                threading.Thread(target=work, name='LimbusLyric-H15UpdateDownload', daemon=True).start()
            except Exception as exc:
                panel._h15_update_download_progress = None
                panel._h15_update_download_result = (False, '', c, f'更新下载失败：{exc}')

        download_verified._ext_project_update = True
        g['_h15_download_verified_installer'] = download_verified

    def show_progress(panel):
        progress = getattr(panel, '_h15_update_download_progress', None)
        if progress is None:
            return
        received, total = progress
        rec_mb = received / 1048576
        if total > 0:
            pct = min(100, received * 100 // total)
            button = f'下载中 {pct}%'
            detail = f'{rec_mb:.1f} MB / {total / 1048576:.1f} MB（{pct}%）'
        else:
            button = '下载中…'
            detail = f'{rec_mb:.1f} MB'
        base = getattr(panel, '_h15_update_download_base', None)
        if base is None:
            base = panel.h12_update_status.toPlainText().split('\n\n正在下载安装器：', 1)[0]
        text = f'{base}\n\n正在下载安装器：{detail}，完成后自动校验 SHA-256…'
        if panel.h12_download_btn.text() != button:
            panel.h12_download_btn.setText(button)
        if panel.h12_update_status.toPlainText() != text:
            panel.h12_update_status.setPlainText(text)

    original_poll = g.get('_h12_poll_async') or g.get('_h15_poll_async')
    if callable(original_poll):
        @functools.wraps(original_poll)
        def poll(panel):
            result = original_poll(panel)
            if getattr(panel, '_h15_update_download_busy', False):
                show_progress(panel)
            elif getattr(panel, '_h15_update_download_base', None) is not None:
                panel._h15_update_download_base = None
                panel._h15_update_download_progress = None
            return result

        g['_h12_poll_async'] = g['_h15_poll_async'] = poll


def _patch_project_updater(module_globals):
    _project_remember_install_dir()
    module_globals['DEFAULT_UPDATE_API_URL'] = PROJECT_UPDATE_API_URL
    module_globals['DEFAULT_RELEASES_PAGE_URL'] = PROJECT_RELEASES_PAGE_URL
    module_globals['_h15_current_version_label'] = lambda: PROJECT_RELEASE_VERSION
    module_globals['_h15_version_key'] = _project_version_key
    _patch_project_downloads(module_globals)

    def refresh_version(root):
        if not hasattr(root, 'findChildren'):
            return
        try:
            label_type = module_globals.get('QLabel') or _qt()['QtWidgets'].QLabel
            version = f'当前版本  ·  v{PROJECT_RELEASE_VERSION}'
            for label in root.findChildren(label_type):
                text = label.text()
                if text.startswith('当前版本') and text != version:
                    label.setText(version)
        except Exception as exc:
            log('更新卡片版本刷新失败', exc=exc)

    make_card = module_globals.get('_h75_make_update_card')
    if callable(make_card) and not getattr(make_card, '_ext_project_update', False):
        @functools.wraps(make_card)
        def update_card(panel):
            card = make_card(panel)
            refresh_version(card)
            return card

        update_card._ext_project_update = True
        module_globals['_h75_make_update_card'] = update_card

    original = module_globals.get('_h15_release_candidate')
    if callable(original) and not getattr(original, '_ext_project_update', False):
        @functools.wraps(original)
        def release_candidate(*args, **kwargs):
            result = original(*args, **kwargs)
            if isinstance(result, dict):
                version = result.get('version')
                result['same_line_stable'] = _project_same_line_stable(version, PROJECT_RELEASE_VERSION)
                result['newer'] = _project_is_newer_release(version, PROJECT_RELEASE_VERSION)
                if not str(result.get('page_url') or '').strip():
                    result['page_url'] = PROJECT_RELEASES_PAGE_URL
            return result

        release_candidate._ext_project_update = True
        module_globals['_h15_release_candidate'] = release_candidate

    original_status = module_globals.get('_h15_update_status')
    if callable(original_status) and not getattr(original_status, '_ext_project_update', False):
        @functools.wraps(original_status)
        def update_status(candidate):
            if isinstance(candidate, dict) and candidate.get('same_line_stable') and not candidate.get('newer'):
                version = str(candidate.get('version') or '').strip().lstrip('vV')
                notes = str(candidate.get('notes') or '').strip()
                message = (f'当前版本：{PROJECT_RELEASE_VERSION}\n'
                           f'当前为抢先体验版，已包含同版本正式版（v{version}）更新及体验功能，无需回退安装正式版。')
                return message + ('\n\n更新内容：\n' + notes if notes else '')
            return original_status(candidate)

        update_status._ext_project_update = True
        module_globals['_h15_update_status'] = update_status

    panel_cls = module_globals.get('ControlPanel')
    if panel_cls is None:
        return

    cleanup_scheduled = False

    def schedule_cleanup(panel):
        nonlocal cleanup_scheduled
        if cleanup_scheduled:
            return
        root = module_globals.get('_CONFIG_ROOT')
        timer = module_globals.get('QTimer')
        if not root or timer is None:
            return

        def cleanup():
            if not getattr(panel, '_h15_update_download_busy', False):
                threading.Thread(target=_cleanup_stale_update_installers,
                                 args=(os.path.join(root, 'updates'),),
                                 name='LimbusLyric-UpdateCleanup', daemon=True).start()

        timer.singleShot(3500, cleanup)
        cleanup_scheduled = True

    def after_load(method, is_init):
        @functools.wraps(method)
        def load(panel, *args, **kwargs):
            result = method(panel, *args, **kwargs)
            refresh_version(panel)
            if is_init and hasattr(panel, 'setWindowTitle'):
                panel.setWindowTitle('LimbusLyric · v' + PROJECT_RELEASE_VERSION)
            if is_init:
                try:
                    schedule_cleanup(panel)
                except Exception as exc:
                    log('更新安装包清理调度失败', exc=exc)
            try:
                edit = getattr(panel, 'h12_update_url_edit', None)
                field = str(edit.text() or '').strip() if edit is not None else ''
                saved = str(getattr(panel, '_h12_update_url', '') or '').strip()
                # Preserve an explicitly configured third-party or GitHub feed.
                url = next((item for item in (field, saved) if item and 'newnew114514' not in item.casefold()),
                           PROJECT_UPDATE_API_URL)
                panel._h12_update_url = url
                if edit is not None:
                    if field != url:
                        edit.setText(url)
                    edit.setPlaceholderText(PROJECT_UPDATE_API_URL + '（也支持 GitHub Release：325pro/LimbusLyric-Plus）')
            except Exception as exc:
                log('更新接口初始化失败', exc=exc)
            return result

        load._ext_project_update = True
        return load

    for name in ('__init__', '_load_config', '_apply_config'):
        method = getattr(panel_cls, name, None)
        if callable(method) and not getattr(method, '_ext_project_update', False):
            setattr(panel_cls, name, after_load(method, name == '__init__'))


def install(module_globals):
    """Entry point called from the frozen main module during import."""
    global _G, _INSTALLED, _HTTP_SESSION
    with _LOCK:
        if _INSTALLED:
            return True
        _G = module_globals
        if getattr(sys, 'frozen', False) and callable(_G.get('_core_normalize_local_lyric_file')):
            # The host carries an older parser in its PYZ. Ship the source parser beside this extension.
            try:
                import limbus_local_lyrics
                _G['_core_normalize_local_lyric_file'] = limbus_local_lyrics.normalize_local_lyric_file
            except ImportError as exc:
                log('新版本地歌词解析器不可用，继续使用内置解析器', exc=exc)
        # Fresh globals mean the old cached clean-name hook and HTTP pool no longer
        # belong to this module instance.
        _clean_cached.cache_clear()
        _HTTP_SESSION = None
        # A re-install must never keep an old daemon pointed at stale globals.
        try:
            with _SPLAYER['lock']:
                previous_bridge = _SPLAYER.get('bridge')
                _SPLAYER['bridge'] = None
                _SPLAYER['takeover_active'] = False
                _SPLAYER['enabled'] = None
                _SPLAYER['cfg_at'] = -1e9
            if previous_bridge is not None:
                previous_bridge.stop()
        except Exception:
            pass
        for key in _STATE:
            _STATE[key] = False
        try:
            _patch_bilingual_dedup(module_globals)
        except Exception as exc:
            log('双语译文去重安装失败', exc=exc)
        # 1.18.0: SPlayer-Next is a native player-combo entry and its direct
        # snapshots must survive the host's process-hint matching.  This runs
        # after the state reset so the flag survives.
        try:
            try:
                _install_splayer_uia_guard(module_globals)
            except Exception as exc:
                log('SPlayer直连UIA保护安装失败', exc=exc)
            registered = _register_splayer_player_spec(module_globals)
            patched = _patch_splayer_source_match(module_globals)
            zero_touch = _patch_splayer_zero_touch(module_globals)
            _STATE['splayer_player_option'] = bool(registered or patched or zero_touch)
            _patch_splayer_h85_topmost(module_globals)
            try:
                _patch_screen_guard_and_spacing(module_globals)
            except Exception as exc:
                log('屏幕校准与字间距优化安装失败', exc=exc)
            try:
                _patch_exit_render_smoothness(module_globals)
            except Exception as exc:
                log('歌词退场渲染优化安装失败', exc=exc)
        except Exception as exc:
            _STATE['splayer_player_option'] = False
            log('SPlayer-Next播放器选项安装失败', exc=exc)
        try:
            _restore_network_routing()
        except Exception:
            pass
        try:
            _patch_splayer_cover_art(module_globals)
        except Exception as exc:
            log('SPlayer 直连封面安装失败', exc=exc)
        try:
            # Prime the in-memory 显示语气词/和声 switch once at install time.
            load_ext_settings(peek=True)
        except Exception as exc:
            log('语气词/和声配置预读失败', exc=exc)
        try:
            _STATE['vocalizations_parser'] = bool(
                _patch_vocalizations_parser(module_globals))
        except Exception as exc:
            _STATE['vocalizations_parser'] = False
            log('语气词/和声解析器安装失败', exc=exc)
        panel_cls = module_globals.get('ControlPanel')
        if panel_cls is not None:
            try:
                _STATE['font_patch'] = bool(_patch_font_ui(panel_cls))
            except Exception as exc:
                _STATE['font_patch'] = False
                log('字体管理层安装失败', exc=exc)
        try:
            _patch_splayer_auto_search(panel_cls)
            loader = getattr(panel_cls, '_load_auto_lyric_cache_from_disk', None)
            if callable(loader):
                panel_cls._load_auto_lyric_cache_from_disk = _make_cache_loader(loader)
                panel_cls._load_auto_lyric_cache_from_disk._limbus_layer = EXT_TAG
                _STATE['cache_patch'] = True
                log('歌词缓存同名冲突清理已安装', detail='hook=load_auto_lyric_cache_from_disk')
        except Exception as exc:
            _STATE['cache_patch'] = False
            log('歌词缓存同名冲突清理安装失败', exc=exc)
        if panel_cls is not None:
            try:
                _STATE['random_patch'] = bool(_patch_random_scopes(panel_cls))
            except Exception as exc:
                _STATE['random_patch'] = False
                log('随机范围安装失败', exc=exc)
        try:
            _STATE['line_size_patch'] = bool(_patch_line_size(module_globals))
        except Exception as exc:
            _STATE['line_size_patch'] = False
            log('每行字号范围安装失败', exc=exc)
        try:
            _STATE['char_size_patch'] = bool(_patch_char_size(panel_cls))
        except Exception as exc:
            _STATE['char_size_patch'] = False
            log('每字字号安装失败', exc=exc)
        try:
            _patch_min_line_stay(module_globals)
        except Exception as exc:
            log('每句最小出场停留安装失败', exc=exc)
        try:
            _STATE['climax_patch'] = bool(_patch_climax_fx(module_globals))
        except Exception as exc:
            _STATE['climax_patch'] = False
            log('高潮加大颤抖安装失败', exc=exc)
        try:
            # Read-only initial configuration; the network thread stays lazy until
            # the first MediaSessionSync snapshot or an explicit UI toggle.
            splayer_direct_cfg(peek=True)
        except Exception:
            pass
        try:
            _STATE['splayer_sync'] = bool(_patch_splayer_sync(module_globals))
        except Exception as exc:
            _STATE['splayer_sync'] = False
            log('SPlayer直连时钟安装失败', exc=exc)
        try:
            # The checkbox itself is created per panel; this wrapper is what makes
            # the install() call above the single integration point for the UI.
            _patch_splayer_ui(panel_cls)
        except Exception as exc:
            log('SPlayer直连开关安装失败', exc=exc)
        try:
            _patch_default_cover(panel_cls)
        except Exception as exc:
            log('默认封面安装失败', exc=exc)
        try:
            _patch_project_updater(module_globals)
        except Exception as exc:
            log('项目更新接口安装失败', exc=exc)
        try:
            _patch_frontend_theme_and_shell(module_globals)
        except Exception as exc:
            log('前端配色与界面安装失败', exc=exc)
        try:
            _STATE['screenshot_patch'] = bool(_patch_screenshot_auto_hide(module_globals))
        except Exception as exc:
            _STATE['screenshot_patch'] = False
            log('截屏自动关词安装失败', exc=exc)
        engine = module_globals.get('LyricSearchEngine')
        if engine is not None:
            try:
                _STATE['identity_patch'] = bool(_patch_identity(engine))
            except Exception as exc:
                _STATE['identity_patch'] = False
                log('同名消歧安装失败', exc=exc)
            try:
                _STATE['search_patch'] = bool(_patch_search(engine))
            except Exception as exc:
                _STATE['search_patch'] = False
                log('同名消歧扩召回安装失败', exc=exc)
        _INSTALLED = True
        log('扩展安装完成', detail=(
            'version=%s | font=%d | identity=%d | retry=%d | route=%d | cache=%d | '
            'random=%d | named_fonts=%s | log=%s') % (
            EXT_VERSION, int(_STATE['font_patch']), int(_STATE['identity_patch']),
            int(_STATE['search_patch']), int(_STATE['route_restored']),
            int(_STATE['cache_patch']), int(_STATE['random_patch']),
            named_fonts_path(), log_path()) + (
                ' | line_size=%d | splayer=%d | splayer_player=%d | '
                'vocalizations=%d | climax=%d' % (
                    int(_STATE['line_size_patch']), int(_STATE['splayer_sync']),
                    int(_STATE['splayer_player_option']),
                    int(_STATE['vocalizations_parser']), int(_STATE['climax_patch']))))
        return True


def status():
    """Small diagnostic helper (used by the build smoke test).

    ``state`` stays for compatibility; ``patches`` mirrors it as plain booleans
    and ``failed`` lists the patches that did not install, so a caller can tell
    a real install from a silently skipped one.
    """
    state = dict(_STATE)
    return {'installed': bool(_INSTALLED), 'version': EXT_VERSION,
            'state': state,
            'patches': {key: bool(value) for key, value in state.items()},
            'failed': sorted(key for key, value in state.items() if not value),
            'splayer_direct': splayer_direct_status(),
            'vocalizations': {'enabled': show_vocalizations_enabled(),
                              'parser': bool(_STATE.get('vocalizations_parser')),
                              'ui': bool(_STATE.get('vocalizations_ui'))},
            'climax_fx': climax_fx_status(),
            'screenshot_auto_hide': screenshot_auto_hide_cfg(),
            'named_fonts': named_fonts_path(), 'log': log_path()}
