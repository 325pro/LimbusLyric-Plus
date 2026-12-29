"""巴士乐友广场 · optional PC plugin. Importing or installing never performs I/O over the network."""
import base64
import json
import os
import queue
import random
import shutil
import signal
import subprocess
import re
import stat
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

_HISTORY = _HOST = _window = None
_DarkDialog = None
USER_AGENT = 'LimbusLyric-Community-PC/1.4.0'
BROWSER_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36')
PLATFORMS = ('网易云音乐', 'QQ音乐', '酷狗音乐')
PLAYER_PREFS = ('跟随当前播放器', 'SPlayer-Next', '网易云音乐', 'QQ音乐', '酷狗音乐', '网页直达')
PRESET_TAGS = ('燃曲', '治愈', '日语', '二次元', '纯音乐', '深夜', '怀旧', '欧美')
ALLOWED_SCHEMES = frozenset(('https', 'orpheus', 'qqmusic', 'kugou', 'spotify'))
_COLOR_RE = re.compile(
    r'^(?:#[0-9A-Fa-f]{6}|rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}'
    r'(?:\s*,\s*(?:\d{1,3}|0?\.\d+|1(?:\.0+)?))?\s*\))$'
)
STARLIGHT_PALETTE = {
    'bg': '#0C0018',
    'surface': '#170D28',
    'field': '#11061F',
    'button': '#2C1C39',
    'hover': '#402948',
    'border': '#4E3353',
    'text': '#F4EEF9',
    'muted': '#B6AFBE',
    'faint': '#888093',
    'accent': '#C888B4',
    'rose': '#E3A7B3',
    'pressed': '#AC749D',
    'ink': '#0C0018',
    'light_ink': '#0C0018',
    'dark_ink': '#0C0018',
    'thumb': '#81577C',
    'track': '#413850',
    'nebula': '#372341',
    'vinyl': '#090314',
    'halo': '#BC82D1',
    'accent_glass': 'rgba(200,136,180,95)',
    'surface_glass': 'rgba(23,13,40,222)',
    'bg_glass': 'rgba(12,0,24,190)',
}
BADGES = {
    'prism': ('#C888B4', '#E3A7B3', '#B59AD6'),
    'mythic': ('#D2B17A', '#E8D2A4', '#C39C62'),
    'crimson': ('#C46B7D', '#DF95A4', '#A85769'),
    'violet': ('#9E86C8', '#C6B3E6', '#8B73B8'),
    'mint': ('#6EA89B', '#9CC9BE', '#5D9388'),
    'rose': ('#C888B4', '#E3A7B3', '#B574A1'),
    'gold': ('#CFAF72', '#E6CE9B', '#BD995A'),
}
TAG_COLORS = (
    ('#2C1C39', '#E3A7B3'),
    ('#271E3B', '#CAB8EA'),
    ('#1D2F32', '#9CCDC4'),
    ('#312529', '#DEC0A3'),
    ('#25243A', '#B8C2E8'),
    ('#331E2D', '#DFA3B5'),
)


def _merge_palette(base, source):
    if not isinstance(source, dict):
        return base
    for key in base:
        val = source.get(key)
        if isinstance(val, str):
            val = val.strip()
            if _COLOR_RE.fullmatch(val):
                base[key] = val
    if 'light_ink' not in source or not isinstance(source.get('light_ink'), str):
        base['light_ink'] = base['ink']
    if 'dark_ink' not in source or not isinstance(source.get('dark_ink'), str):
        base['dark_ink'] = base['ink']
    return base


def _ext_manager_module():
    for name in ('limbus_ext_manager', 'ext.limbus_ext_manager'):
        mod = sys.modules.get(name)
        if mod is not None:
            return mod
    return None


def _host_panel(host):
    try:
        if not isinstance(host, dict):
            return None
        add_btn = host.get('add_entry_button')
        owner = getattr(add_btn, '__self__', None)
        return getattr(owner, 'panel', None)
    except Exception:
        return None


def _host_palette(host):
    """Obtain the live LimbusLyric host theme palette, falling back to exact starlight."""
    pal = dict(STARLIGHT_PALETTE)
    try:
        getter = host.get('get_theme_palette') if isinstance(host, dict) else None
        if callable(getter):
            raw = getter()
            if isinstance(raw, dict) and raw:
                return _merge_palette(pal, raw)
    except Exception:
        pass
    try:
        panel = _host_panel(host)
        live = getattr(panel, '_ext_frontend_colors', None) if panel is not None else None
        if isinstance(live, dict) and live:
            return _merge_palette(pal, live)
        ext_mod = _ext_manager_module()
        if ext_mod is not None:
            colors_fn = getattr(ext_mod, '_frontend_colors', None)
            if callable(colors_fn):
                settings_fn = getattr(ext_mod, 'load_ext_settings', None)
                settings = settings_fn() if callable(settings_fn) else {}
                theme_id = str((settings or {}).get('frontend_theme') or 'starlight').strip().lower()
                if theme_id == 'custom':
                    raw = colors_fn((settings or {}).get('frontend_custom_palette'))
                    if isinstance(raw, dict):
                        return _merge_palette(pal, raw)
                elif theme_id == 'starlight':
                    star = getattr(ext_mod, '_STARLIGHT_PALETTE', None)
                    if isinstance(star, dict):
                        raw = colors_fn(star)
                        if isinstance(raw, dict):
                            return _merge_palette(pal, raw)
    except Exception:
        pass
    return pal


def build_style(pal=None):
    """Build cohesive QSS matching LimbusLyric ControlPanel's live theme palette."""
    p = _merge_palette(dict(STARLIGHT_PALETTE), pal if isinstance(pal, dict) else {})
    return """
QDialog {
    background: %(bg)s;
    color: %(text)s;
    font: 13px "Segoe UI Variable Text", "Microsoft YaHei UI", "Microsoft YaHei";
}
QWidget {
    color: %(text)s;
    font: 13px "Segoe UI Variable Text", "Microsoft YaHei UI", "Microsoft YaHei";
}
QScrollArea, QScrollArea QWidget#paper { background: transparent; border: 0; }
QFrame#hero {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,
        stop:0 %(nebula)s, stop:0.52 %(surface)s, stop:1 %(bg)s);
    border: 1px solid %(accent_glass)s;
    border-radius: 16px;
}
QLabel#heroTitle { font-size: 20px; font-weight: bold; color: %(text)s; }
QLabel#heroSub { font-size: 12px; color: %(muted)s; }
QPushButton#heroPrimary {
    background: %(accent)s;
    color: %(ink)s;
    border: 1px solid %(rose)s;
    border-radius: 10px;
    padding: 8px 16px;
    font-weight: bold;
    font-size: 13px;
}
QPushButton#heroPrimary:hover {
    background: %(rose)s;
    color: %(light_ink)s;
    border-color: %(rose)s;
}
QPushButton#heroPrimary:pressed {
    background: %(pressed)s;
    color: %(dark_ink)s;
    border-color: %(accent)s;
}
QFrame#profileStrip {
    background: %(surface)s;
    border: 1px solid %(border)s;
    border-radius: 13px;
}
QFrame#card {
    background: %(surface)s;
    border: 1px solid %(border)s;
    border-radius: 13px;
}
QFrame#card:hover {
    border: 1px solid %(accent)s;
}
QFrame#track {
    background: %(field)s;
    border: 1px solid %(border)s;
    border-radius: 11px;
}
QFrame#inlineComments {
    background: %(field)s;
    border: 1px solid %(border)s;
    border-radius: 10px;
}
QFrame#commentRow {
    background: transparent;
    border: 0;
    border-top: 1px solid %(border)s;
}
QFrame#commentRowFirst {
    background: transparent;
    border: 0;
}
QFrame#divider {
    background: %(border)s;
    max-height: 1px;
    min-height: 1px;
    border: 0;
}
QLabel { background: transparent; border: 0; }
QLabel#title { font-size: 18px; font-weight: bold; color: %(text)s; }
QLabel#song { font-size: 16px; font-weight: bold; color: %(text)s; }
QLabel#author { font-size: 13px; font-weight: bold; color: %(text)s; }
QLabel#commentAuthor { font-size: 12px; font-weight: bold; color: %(text)s; }
QLabel#commentBody { font-size: 13px; color: %(text)s; }
QLabel#admin {
    background: %(hover)s;
    color: %(rose)s;
    border: 1px solid %(accent)s;
    border-radius: 6px;
    padding: 1px 6px;
    font-size: 11px;
    font-weight: bold;
}
QLabel#quiet { color: %(muted)s; font-size: 12px; }
QLabel#faint { color: %(faint)s; font-size: 11px; }
QLabel#tag {
    background: %(hover)s;
    border: 1px solid %(accent)s;
    border-radius: 7px;
    padding: 1px 7px;
    color: %(rose)s;
    font-size: 11px;
    font-weight: bold;
}
QLabel#platform {
    background: %(button)s;
    color: %(rose)s;
    border: 1px solid %(border)s;
    border-radius: 7px;
    padding: 2px 7px;
    font-size: 11px;
}
QLabel#client {
    background: %(field)s;
    color: %(faint)s;
    border: 1px solid %(border)s;
    border-radius: 6px;
    padding: 1px 6px;
    font-size: 11px;
}
QLabel#quote {
    background: %(field)s;
    border-left: 3px solid %(accent)s;
    border-radius: 6px;
    padding: 8px 12px;
    color: %(rose)s;
    font-size: 13px;
}
QLabel#notice { color: %(rose)s; font-size: 12px; padding: 2px; }
QLabel#coverPreview {
    background: %(field)s;
    border: 1px solid %(border)s;
    border-radius: 10px;
}
QLineEdit, QPlainTextEdit, QComboBox, QComboBox QAbstractItemView {
    background: %(field)s;
    color: %(text)s;
    border: 1px solid %(border)s;
    padding: 6px 10px;
    border-radius: 8px;
    selection-background-color: %(hover)s;
    selection-color: %(text)s;
}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {
    border-color: %(accent)s;
}
QLineEdit#search { border-radius: 10px; padding: 6px 12px; }
QComboBox#prefs { border-radius: 8px; padding: 5px 10px; font-size: 12px; }
QPushButton {
    background: %(button)s;
    color: %(text)s;
    border: 1px solid %(border)s;
    padding: 5px 12px;
    border-radius: 8px;
}
QPushButton:hover {
    background: %(hover)s;
    border-color: %(accent)s;
    color: %(text)s;
}
QPushButton:pressed { background: %(field)s; }
QPushButton#primary {
    background: %(accent)s;
    color: %(ink)s;
    border: 1px solid %(rose)s;
    border-radius: 8px;
    padding: 6px 14px;
    font-weight: bold;
}
QPushButton#primary:hover {
    background: %(rose)s;
    color: %(light_ink)s;
    border-color: %(rose)s;
}
QPushButton#primary:pressed {
    background: %(pressed)s;
    color: %(dark_ink)s;
    border-color: %(accent)s;
}
QPushButton#pill {
    background: %(button)s;
    border: 1px solid %(border)s;
    border-radius: 10px;
    padding: 4px 11px;
    font-size: 12px;
    color: %(text)s;
}
QPushButton#pill:hover {
    background: %(hover)s;
    border-color: %(accent)s;
    color: %(text)s;
}
QPushButton#tab {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 6px 12px;
    font-size: 13px;
    color: %(muted)s;
}
QPushButton#tab:hover {
    background: %(button)s;
    border-color: %(border)s;
    color: %(text)s;
}
QPushButton#tab:checked {
    background: %(hover)s;
    border: 1px solid %(accent)s;
    color: %(rose)s;
    font-weight: bold;
}
QPushButton#listen {
    background: %(accent)s;
    color: %(ink)s;
    border: 1px solid %(rose)s;
    border-radius: 10px;
    padding: 6px 14px;
    font-weight: bold;
    font-size: 13px;
}
QPushButton#listen:hover {
    background: %(rose)s;
    color: %(light_ink)s;
    border-color: %(rose)s;
}
QPushButton#listen:pressed {
    background: %(pressed)s;
    color: %(dark_ink)s;
    border-color: %(accent)s;
}
QPushButton#listen:disabled {
    background: %(field)s;
    color: %(faint)s;
    border-color: %(track)s;
}
QPushButton#action {
    background: %(button)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
    padding: 4px 10px;
    font-size: 12px;
    color: %(muted)s;
}
QPushButton#action:hover {
    background: %(hover)s;
    border-color: %(accent)s;
    color: %(text)s;
}
QPushButton#action:checked, QPushButton#action[active="true"] {
    background: %(hover)s;
    border: 1px solid %(accent)s;
    color: %(rose)s;
    font-weight: bold;
}
QPushButton#commentAction {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 2px 7px;
    font-size: 11px;
    color: %(faint)s;
}
QPushButton#commentAction:hover {
    background: %(button)s;
    border-color: %(border)s;
    color: %(text)s;
}
QPushButton#tagToggle {
    background: %(button)s;
    border: 1px solid %(border)s;
    border-radius: 10px;
    padding: 5px 10px;
    font-size: 12px;
    color: %(muted)s;
}
QPushButton#tagToggle:hover {
    background: %(hover)s;
    border-color: %(accent)s;
    color: %(text)s;
}
QPushButton#tagToggle:checked {
    background: %(hover)s;
    border: 1px solid %(accent)s;
    color: %(rose)s;
    font-weight: bold;
}
QPushButton#tagChip {
    background: %(hover)s;
    border: 1px solid %(accent)s;
    border-radius: 9px;
    padding: 3px 9px;
    font-size: 12px;
    color: %(rose)s;
}
QPushButton#tagChip:hover {
    background: %(button)s;
    border-color: %(rose)s;
}
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#heroPrimary:disabled {
    color: %(faint)s;
    background: %(field)s;
    border-color: %(track)s;
}
QMenu {
    background: %(surface)s;
    color: %(text)s;
    border: 1px solid %(border)s;
    padding: 4px;
    border-radius: 8px;
}
QMenu::item { padding: 5px 16px; border-radius: 6px; }
QMenu::item:selected { background: %(hover)s; color: %(rose)s; }
QMenu::separator { height: 1px; background: %(border)s; margin: 4px 8px; }
QScrollBar:vertical { width: 6px; background: transparent; margin: 2px 0; }
QScrollBar::handle:vertical { background: %(thumb)s; min-height: 32px; border-radius: 3px; }
QScrollBar::handle:vertical:hover { background: %(accent)s; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QFrame#playlistCard {
    background: %(surface)s;
    border: 1px solid %(accent)s;
    border-radius: 13px;
}
QFrame#playlistCard:hover { border: 1px solid %(rose)s; }
QFrame#playlistDock {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
        stop:0 %(surface)s, stop:0.55 %(field)s, stop:1 %(surface)s);
    border: 1px solid %(accent)s;
    border-radius: 12px;
}
QFrame#playlistQueueRow {
    background: %(field)s;
    border: 1px solid %(border)s;
    border-radius: 9px;
}
QLabel#playlistInfo { font-size: 13px; font-weight: bold; color: %(text)s; }
QLabel#playlistTime { color: %(muted)s; font-size: 12px; }
QSlider::groove:horizontal {
    height: 5px;
    background: %(track)s;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: %(accent)s;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: %(accent)s;
    border: 1px solid %(rose)s;
    width: 12px;
    margin: -5px 0;
    border-radius: 6px;
}
QSlider::handle:horizontal:hover { background: %(rose)s; }
QSlider::handle:horizontal:disabled {
    background: %(track)s;
    border-color: %(border)s;
}
""" % p


STYLE = build_style(STARLIGHT_PALETTE)


def _protect(data, decrypt=False):
    """Bind saved credentials to this Windows user, never fall back to cleartext on Windows."""
    import ctypes as c

    class Blob(c.Structure):
        _fields_ = [('size', c.c_uint32), ('data', c.c_void_p)]

    buffer = c.create_string_buffer(data)
    src, dst = Blob(len(data), c.addressof(buffer)), Blob()
    crypt = c.windll.crypt32
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(c.byref(src), None, None, None, None, 1, c.byref(dst)):
        raise OSError('Windows 凭据保护不可用')
    try:
        return c.string_at(dst.data, dst.size)
    finally:
        c.windll.kernel32.LocalFree(c.c_void_p(dst.data))


def _owner_only(path):
    if os.name != 'nt':
        os.chmod(path, 0o600)
        return
    import ctypes as c
    security = c.windll.advapi32
    descriptor = c.c_void_p()
    if not security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            'D:P(A;;FA;;;OW)', 1, c.byref(descriptor), None):
        raise OSError('无法限制登录文件权限')
    try:
        if not security.SetFileSecurityW(str(path), c.c_uint32(0x80000004), descriptor):
            raise OSError('无法设置登录文件权限')
    finally:
        c.windll.kernel32.LocalFree(descriptor)


def _session(path, token=None):
    if token is None:
        try:
            obj = json.loads(path.read_text(encoding='utf-8'))
            if os.name == 'nt':
                return _protect(base64.b64decode(obj['dpapi'], validate=True), True).decode('ascii')
            return obj['token']
        except Exception:
            return ''
    if not token:
        path.unlink(missing_ok=True)
        return
    obj = ({'dpapi': base64.b64encode(_protect(token.encode('ascii'))).decode('ascii')}
           if os.name == 'nt' else {'token': token})
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            _owner_only(tmp)
            json.dump(obj, out)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _hex_to_colorref(hex_color):
    """Convert #RRGGBB to Win32 COLORREF (0x00BBGGRR), returning None if invalid."""
    if not isinstance(hex_color, str):
        return None
    text = hex_color.strip()
    if not re.fullmatch(r'#[0-9A-Fa-f]{6}', text):
        return None
    r = int(text[1:3], 16)
    g = int(text[3:5], 16)
    b = int(text[5:7], 16)
    return (b << 16) | (g << 8) | r


def _enable_dark_titlebar(dialog, pal=None):
    """Enable native Windows dark title bar and Win11 caption/border/text tinting; never fatal."""
    if os.name != 'nt' or dialog is None:
        return False
    w_mod = globals().get('W')
    if w_mod is None:
        return False
    try:
        app = w_mod.QApplication.instance()
        if app is None or app.platformName().lower() != 'windows':
            return False
    except Exception:
        return False
    p = _merge_palette(dict(STARLIGHT_PALETTE), pal) if isinstance(pal, dict) and pal else _host_palette(_HOST)
    try:
        import ctypes
        hwnd = int(dialog.winId())
        if not hwnd:
            return False
        dwm = ctypes.windll.dwmapi
        applied = False
        value = ctypes.c_int(1)
        for attribute in (20, 19):
            try:
                result = dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), ctypes.c_uint(attribute),
                    ctypes.byref(value), ctypes.c_uint(ctypes.sizeof(value)))
                if result == 0:
                    applied = True
                    break
            except Exception:
                continue
        for attribute, key in ((35, 'bg'), (34, 'border'), (36, 'text')):
            cref = _hex_to_colorref(p.get(key))
            if cref is None:
                continue
            try:
                color_val = ctypes.c_uint(cref)
                result = dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), ctypes.c_uint(attribute),
                    ctypes.byref(color_val), ctypes.c_uint(ctypes.sizeof(color_val)))
                if result == 0:
                    applied = True
            except Exception:
                continue
        return applied
    except Exception:
        return False


def _is_proxy_error(exc):
    """Only retry a failed proxy connection, never a response read timeout."""
    pending, seen = [exc], set()
    while pending:
        err = pending.pop()
        if not isinstance(err, BaseException) or id(err) in seen:
            continue
        seen.add(id(err))
        kind = type(err).__name__
        if kind in ('ReadTimeout', 'ReadTimeoutError'):
            continue
        message = str(err).lower()
        if kind == 'ProxyError' or any(phrase in message for phrase in (
                'unable to connect to proxy', 'cannot connect to proxy',
                'failed to connect to proxy', 'proxy connection failed')):
            return True
        pending.extend((err.__cause__ or err.__context__, getattr(err, 'reason', None),
                        getattr(err, 'original_error', None), *err.args))
    return False


def _http_request(method, url, **kwargs):
    import requests
    try:
        return requests.request(method, url, **kwargs)
    except Exception as exc:
        if not _is_proxy_error(exc):
            raise

    # Keep the private session alive until the caller finishes streaming.
    direct = requests.Session()
    direct.trust_env = False
    try:
        response = direct.request(method, url, **kwargs)
        original_close = response.close

        def close():
            response.close = original_close
            try:
                original_close()
            finally:
                direct.close()

        response.close = close
        return response
    except Exception:
        direct.close()
        raise


def _request(results, serial, base, method, path, payload, token):
    """The worker owns only plain data. No widget access, even during shutdown."""
    status = 0
    try:
        headers = {'User-Agent': USER_AGENT}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        with _http_request(method, base + path, json=payload, headers=headers,
                           timeout=(5, 15), allow_redirects=False) as response:
            status = response.status_code
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError()
            error = '' if status == 200 and body.get('ok') else str(body.get('error') or '请求失败')
    except Exception:
        body, error = {}, '连接广场失败，请检查网络后重试。'
    results.put((serial, status, body, error))


def _captcha(svg, pal=None):
    # Accept only the server's small inline vector drawing, never external resources.
    if len(svg) > 32768 or re.search(r'<!|href|url\(|<(?!/?(?:svg|rect|circle|path)\b)', svg, re.I):
        raise ValueError('验证码图片异常')
    p = pal or STARLIGHT_PALETTE
    data = svg.encode('utf-8')
    pix = G.QPixmap(164, 56)
    pix.fill(G.QColor(p['field']))
    try:
        from PyQt5.QtSvg import QSvgRenderer
        renderer = QSvgRenderer(C.QByteArray(data))
        if renderer.isValid():
            painter = G.QPainter(pix)
            try:
                renderer.render(painter)
            finally:
                painter.end()
            return pix
    except ImportError:
        pass
    other = G.QPixmap()
    if other.loadFromData(data, 'SVG'):
        return other
    # The frozen host may omit both QtSvg and qsvg. Draw the server's actual path cells.
    glyphs = re.findall(r'fill="(#[0-9a-f]{6})" transform="translate\((\d+) (\d+)\) '
                        r'rotate\((-?\d+) 12 17\)" d="([^"]+)"', svg)
    if len(glyphs) != 4:
        raise ValueError('请点击刷新验证码')
    painter = G.QPainter(pix)
    try:
        painter.setRenderHint(G.QPainter.Antialiasing)
        painter.setPen(G.QColor(p['thumb']))
        for x, y in re.findall(r'circle cx="(\d+)" cy="(\d+)"', svg):
            painter.drawPoint(int(x), int(y))
        for color, x, y, angle, path in glyphs:
            painter.save()
            painter.translate(int(x) + 12, int(y) + 17)
            painter.rotate(int(angle))
            for left, top in re.findall(r'M(\d+) (\d+)h5v5h-5z', path):
                painter.fillRect(int(left) - 12, int(top) - 17, 5, 5, G.QColor(color))
            painter.restore()
        curve = G.QColor(p['rose'])
        curve.setAlpha(155)
        painter.setPen(curve)
        for y, control, end in re.findall(r'M0 (\d+) Q75 (\d+) 164 (\d+)', svg):
            path = G.QPainterPath(C.QPointF(0, int(y)))
            path.quadTo(75, int(control), 164, int(end))
            painter.drawPath(path)
    finally:
        painter.end()
    return pix


def _row(box):
    line = W.QHBoxLayout()
    line.setSpacing(8)
    box.addLayout(line)
    return line


def _label(box, text, style='', wrap=True):
    label = W.QLabel()
    label.setTextFormat(C.Qt.PlainText)
    label.setText(str(text))
    label.setObjectName(style)
    label.setWordWrap(wrap)
    label.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
    if style in ('tag', 'platform', 'client', 'admin'):
        label.setSizePolicy(W.QSizePolicy.Maximum, W.QSizePolicy.Fixed)
        box.addWidget(label, 0, C.Qt.AlignVCenter)
    else:
        box.addWidget(label)
    return label


def _badge(row, title, compact=False):
    if title:
        colors = BADGES.get(title['style'], BADGES['rose'])
        stops = ','.join('stop:%.3f %s' % (i / (len(colors) - 1), color) for i, color in enumerate(colors))
        label = _label(row, title['icon'] + ' ' + title['name'], wrap=False)
        label.setSizePolicy(W.QSizePolicy.Maximum, W.QSizePolicy.Fixed)
        pad = '1px 7px' if compact else '3px 9px'
        radius = '7px' if compact else '8px'
        size = '11px' if compact else '11px'
        label.setStyleSheet(
            'color:#120618; font-weight:bold; font-size:%s; border-radius:%s; padding:%s;'
            'border:1px solid rgba(244,238,249,75);'
            'background:qlineargradient(x1:0,y1:0,x2:1,y2:0,%s);' % (size, radius, pad, stops))
        row.setAlignment(label, C.Qt.AlignVCenter)


def _tag_chip(row, tag, index=0, pal=None):
    p = pal or STARLIGHT_PALETTE
    background, foreground = TAG_COLORS[index % len(TAG_COLORS)]
    label = _label(row, '#' + str(tag).lstrip('#'), wrap=False)
    label.setStyleSheet('background:%s; color:%s; border:1px solid %s;'
                        'border-radius:8px; padding:2px 8px; font-size:11px;'
                        % (background, foreground, p['border']))
    return label


def _resource_url(base, path):
    """Join a server-validated API-relative resource path without duplicating the API prefix."""
    base = str(base).rstrip('/')
    if path.startswith('/app/api/community/'):
        prefix = '/app/api/community'
        if base.endswith(prefix):
            return base[:-len(prefix)] + path
    return base + path


def _fetch_image(results, base, path, limit):
    """Only fetch a validated resource under the API origin. Never send a session."""
    raw = b''
    try:
        with _http_request('GET', _resource_url(base, path), timeout=(4, 8), stream=True,
                           allow_redirects=False) as response:
            mime = response.headers.get('Content-Type', '').split(';')[0].strip()
            if response.status_code != 200 or mime not in ('image/png', 'image/jpeg', 'image/webp'):
                return
            data = bytearray()
            for part in response.iter_content(16384):
                if len(data) + len(part) > limit:
                    return
                data.extend(part)
            raw = bytes(data)
    except Exception:
        pass
    finally:
        results.put((path, raw))


def _fetch_avatar(results, base, path):
    _fetch_image(results, base, path, 128 * 1024)


def _fetch_cover(results, base, path):
    _fetch_image(results, base, path, 300 * 1024)


def _square(raw, side, fit=False):
    if raw.startswith(b'\x89PNG\r\n\x1a\n'):
        fmt = b'png'
    elif raw.startswith(b'\xff\xd8\xff'):
        fmt = b'jpeg'
    elif raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        fmt = b'webp'
    else:
        raise ValueError('请选择 PNG、JPG 或 WebP 图片。')
    buf = C.QBuffer()
    buf.setData(raw)
    buf.open(C.QIODevice.ReadOnly)
    reader = G.QImageReader(buf, fmt)
    reader.setAutoDetectImageFormat(False)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isEmpty() or size.width() * size.height() > 32000000:
        raise ValueError('图片无法读取或分辨率过大，请换一张图片。')
    scaled = size.scaled(side, side, C.Qt.KeepAspectRatio if fit else C.Qt.KeepAspectRatioByExpanding)
    if max(scaled.width(), scaled.height()) > 8192:
        raise ValueError('图片比例过于狭长，请先裁剪。')
    if (max if fit else min)(size.width(), size.height()) > side:
        reader.setScaledSize(scaled)
    image = reader.read()
    if image.isNull():
        raise ValueError('图片解码失败，请尝试 JPG 或 PNG 图片。')
    if fit:
        if max(image.width(), image.height()) > side:
            image = image.scaled(side, side, C.Qt.KeepAspectRatio, C.Qt.SmoothTransformation)
        return G.QPixmap.fromImage(image)
    pic = G.QPixmap.fromImage(image).scaled(side, side, C.Qt.KeepAspectRatioByExpanding, C.Qt.SmoothTransformation)
    return pic.copy((pic.width() - side) // 2, (pic.height() - side) // 2, side, side)


def _rounded_pixmap(pic, side, radius=None):
    radius = max(2, side // 5) if radius is None else radius
    result = G.QPixmap(side, side)
    result.fill(C.Qt.transparent)
    scaled = pic.scaled(side, side, C.Qt.KeepAspectRatioByExpanding, C.Qt.SmoothTransformation)
    left = max(0, (scaled.width() - side) // 2)
    top = max(0, (scaled.height() - side) // 2)
    cropped = scaled.copy(left, top, side, side)
    painter = G.QPainter(result)
    try:
        painter.setRenderHint(G.QPainter.Antialiasing)
        painter.setRenderHint(G.QPainter.SmoothPixmapTransform)
        clip = G.QPainterPath()
        clip.addRoundedRect(0, 0, side, side, radius, radius)
        painter.setClipPath(clip)
        painter.drawPixmap(0, 0, cropped)
    finally:
        painter.end()
    return result


def _vinyl_icon(side=64, pal=None):
    """Self-drawn obsidian vinyl placeholder matching host record_paint palette."""
    p = pal or STARLIGHT_PALETTE
    pix = G.QPixmap(side, side)
    pix.fill(C.Qt.transparent)
    painter = G.QPainter(pix)
    try:
        painter.setRenderHint(G.QPainter.Antialiasing)
        painter.setRenderHint(G.QPainter.SmoothPixmapTransform)
        clip = G.QPainterPath()
        clip.addRoundedRect(0, 0, side, side, max(4, side // 6), max(4, side // 6))
        painter.setClipPath(clip)
        backdrop = G.QLinearGradient(0, 0, side, side)
        backdrop.setColorAt(0.0, G.QColor(p['nebula']))
        backdrop.setColorAt(0.55, G.QColor(p['surface']))
        backdrop.setColorAt(1.0, G.QColor(p['bg']))
        painter.fillRect(0, 0, side, side, G.QBrush(backdrop))
        center = side / 2.0
        radius = side * 0.40
        painter.setBrush(G.QColor(p['vinyl']))
        painter.setPen(G.QPen(G.QColor(p['thumb']), max(1.0, side / 64.0)))
        painter.drawEllipse(C.QPointF(center, center), radius, radius)
        painter.setBrush(C.Qt.NoBrush)
        groove = G.QColor(p['rose'])
        for factor, alpha in ((0.88, 56), (0.72, 34), (0.56, 28)):
            groove.setAlpha(alpha)
            painter.setPen(G.QPen(groove, max(0.8, side / 72.0)))
            painter.drawEllipse(C.QPointF(center, center), radius * factor, radius * factor)
        painter.setPen(C.Qt.NoPen)
        for frac, key in ((0.18, 'accent'), (0.12, 'rose'), (0.05, 'vinyl')):
            painter.setBrush(G.QColor(p[key]))
            painter.drawEllipse(C.QPointF(center, center), radius * frac, radius * frac)
    finally:
        painter.end()
    return pix


def _cover_placeholder(side=72, pal=None):
    p = pal or STARLIGHT_PALETTE
    pix = G.QPixmap(side, side)
    pix.fill(C.Qt.transparent)
    painter = G.QPainter(pix)
    try:
        painter.setRenderHint(G.QPainter.Antialiasing)
        clip = G.QPainterPath()
        clip.addRoundedRect(0, 0, side, side, max(4, side // 6), max(4, side // 6))
        painter.setClipPath(clip)
        gradient = G.QLinearGradient(0, 0, side, side)
        gradient.setColorAt(0, G.QColor(p['nebula']))
        gradient.setColorAt(1, G.QColor(p['surface']))
        painter.fillRect(0, 0, side, side, G.QBrush(gradient))
        painter.setPen(G.QColor(p['rose']))
        font = painter.font()
        font.setPixelSize(int(side * 0.42))
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(pix.rect(), C.Qt.AlignCenter, '♪')
    finally:
        painter.end()
    return pix


def _decode_cover_b64(text):
    if not isinstance(text, str):
        return b''
    cleaned = text.strip()
    if not cleaned:
        return b''
    if cleaned.startswith('data:'):
        comma = cleaned.find(',')
        if comma == -1 or ';base64' not in cleaned[:comma].lower():
            return b''
        cleaned = cleaned[comma + 1:].strip()
    cleaned = re.sub(r'\s+', '', cleaned)
    if not cleaned or len(cleaned) > 22 * 1024 * 1024:
        return b''
    return base64.b64decode(cleaned, validate=True)


def _read_cover_file(path_val):
    if not isinstance(path_val, (str, os.PathLike)):
        return b''
    raw_path = str(path_val).strip()
    if not raw_path:
        return b''
    path = Path(raw_path)
    if path.is_symlink():
        return b''
    st = path.stat()
    if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= 16 * 1024 * 1024:
        return b''
    with open(path, 'rb') as src:
        data = src.read(16 * 1024 * 1024 + 1)
    if not 0 < len(data) <= 16 * 1024 * 1024:
        return b''
    return data


def _encode_cover(pix, limit=140 * 1024):
    for quality in (90, 82, 74, 66, 58, 50, 42, 34, 26, 20):
        out = C.QBuffer()
        out.open(C.QIODevice.WriteOnly)
        if pix.save(out, 'JPEG', quality):
            data = bytes(out.data())
            if 0 < len(data) <= limit:
                return data
    out = C.QBuffer()
    out.open(C.QIODevice.WriteOnly)
    if pix.save(out, 'PNG'):
        data = bytes(out.data())
        if 0 < len(data) <= limit:
            return data
    raise ValueError('封面图片过大，请换一张更简洁的图片。')


def _portrait(user, image, side=44, pal=None):
    p = pal or STARLIGHT_PALETTE
    px = max(24, int(side) * 2)
    pic = G.QPixmap(px, px)
    pic.fill(C.Qt.transparent)
    painter = G.QPainter(pic)
    try:
        painter.setRenderHint(G.QPainter.Antialiasing)
        painter.setRenderHint(G.QPainter.SmoothPixmapTransform)
        default_ring = (p['accent'], p['rose'], p['thumb'])
        colors = BADGES.get((user.get('title') or {}).get('style'), default_ring)
        half = px / 2.0
        ring = G.QConicalGradient(half, half, 60)
        for i, color in enumerate(colors):
            ring.setColorAt(i / (len(colors) - 1), G.QColor(color))
        painter.setPen(C.Qt.NoPen)
        painter.setBrush(G.QBrush(ring))
        painter.drawEllipse(1, 1, px - 2, px - 2)
        pad1 = max(3, px // 15)
        pad2 = pad1 + max(2, px // 28)
        painter.setBrush(G.QColor(p['surface']))
        painter.drawEllipse(pad1, pad1, px - 2 * pad1, px - 2 * pad1)
        inner_size = px - 2 * pad2
        clip = G.QPainterPath()
        clip.addEllipse(pad2, pad2, inner_size, inner_size)
        painter.setClipPath(clip)
        if image is not None:
            painter.drawPixmap(pad2, pad2, inner_size, inner_size, image)
        else:
            gradient = G.QLinearGradient(pad2, pad2, pad2 + inner_size, pad2 + inner_size)
            gradient.setColorAt(0, G.QColor(p['rose']))
            gradient.setColorAt(1, G.QColor(p['accent']))
            painter.fillPath(clip, G.QBrush(gradient))
            font = painter.font()
            font.setBold(True)
            font.setPixelSize(max(12, int(px * 0.40)))
            painter.setFont(font)
            painter.setPen(G.QColor(p['ink']))
            painter.drawText(pic.rect(), C.Qt.AlignCenter, (user.get('display_name') or '?')[:1])
    finally:
        painter.end()
    pic.setDevicePixelRatio(2)
    return pic


def _short_time(ts):
    try:
        ts = float(ts or 0)
    except (TypeError, ValueError):
        return ''
    if ts <= 0:
        return ''
    now = time.time()
    diff = now - ts
    if 0 <= diff < 60:
        return '刚刚'
    if 60 <= diff < 3600:
        return '%d 分钟前' % int(diff // 60)
    if 3600 <= diff < 86400:
        return '%d 小时前' % int(diff // 3600)
    lt = time.localtime(ts)
    if lt.tm_year == time.localtime(now).tm_year:
        return time.strftime('%m-%d %H:%M', lt)
    return time.strftime('%Y-%m-%d', lt)


def _author(view, box, author, prefix='', award=None):
    row = _row(box)
    view.avatar(row, author)
    _label(row, prefix + author['display_name'] + (' · 管理员' if author['is_admin'] else ''))
    _badge(row, award or author.get('title'))
    row.addStretch()


def _card(box):
    frame = W.QFrame()
    frame.setObjectName('card')
    frame.setAttribute(C.Qt.WA_Hover, True)
    box.addWidget(frame)
    inner = W.QVBoxLayout(frame)
    inner.setContentsMargins(18, 14, 18, 14)
    inner.setSpacing(10)
    return inner


def _clear(box):
    while box.count():
        item = box.takeAt(0)
        if item.widget() is not None:
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout() is not None:
            _clear(item.layout())
            item.layout().deleteLater()


def _input(box, hint, length=80):
    field = W.QLineEdit()
    field.setMaxLength(length)
    field.setPlaceholderText(hint)
    box.addWidget(field)
    return field


def _scroll(box):
    area = W.QScrollArea()
    area.setWidgetResizable(True)
    page = W.QWidget()
    page.setObjectName('paper')
    inner = W.QVBoxLayout(page)
    inner.setAlignment(C.Qt.AlignTop)
    inner.setContentsMargins(0, 0, 8, 0)
    inner.setSpacing(14)
    area.setWidget(page)
    box.addWidget(area, 1)
    return area, inner


# ---- One-click listen resolution -------------------------------------------------

def _norm_text(value):
    return re.sub(r'[\W_]+', '', str(value or '').casefold())


def _song_score(title, artist, candidate_name, candidate_artists):
    t, a = _norm_text(title), _norm_text(artist)
    n = _norm_text(candidate_name)
    names = [str(name) for name in (candidate_artists or []) if _norm_text(name)]
    joined = _norm_text(' '.join(names))
    score = 0.0
    if t and n:
        if t == n:
            score += 100.0
        elif t in n or n in t:
            score += 55.0 + 20.0 * min(len(t), len(n)) / max(len(t), len(n))
        else:
            score += 35.0 * SequenceMatcher(None, t, n).ratio()
    if a and joined:
        if a == joined:
            score += 45.0
        elif a in joined or joined in a:
            score += 32.0
        else:
            ratios = [SequenceMatcher(None, a, _norm_text(name)).ratio() for name in names]
            score += 28.0 * (max(ratios) if ratios else SequenceMatcher(None, a, joined).ratio())
    elif not a and t and n:
        score += 5.0
    return score


def _protocol_installed(scheme):
    if os.name != 'nt':
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, scheme + r'\shell\open\command') as key:
            try:
                command, _ = winreg.QueryValueEx(key, '')
            except OSError:
                command = ''
            return bool(str(command or '').strip())
    except Exception:
        return False


def _normalize_player_name(value):
    text = str(value or '').strip()
    if not text:
        return ''
    low = text.casefold()
    for canonical, hints in (
        ('SPlayer-Next', ('splayer',)),
        ('网易云音乐', ('网易云', 'cloudmusic', 'netease', 'orpheus')),
        ('QQ音乐', ('qq音乐', 'qqmusic', 'qq music')),
        ('酷狗音乐', ('酷狗', 'kugou', 'kgmusic')),
        ('Spotify', ('spotify',)),
        ('Apple Music', ('apple music', 'applemusic')),
    ):
        if any(h in low for h in hints):
            return canonical
    return ''


def _running_players():
    """Inspect running Windows processes without spawning any shell subprocess."""
    found = set()
    if os.name != 'nt':
        return found
    try:
        import ctypes as c
        from ctypes import wintypes

        class PROCESSENTRY32W(c.Structure):
            _fields_ = [
                ('dwSize', wintypes.DWORD),
                ('cntUsage', wintypes.DWORD),
                ('th32ProcessID', wintypes.DWORD),
                ('th32DefaultHeapID', c.c_void_p),
                ('th32ModuleID', wintypes.DWORD),
                ('cntThreads', wintypes.DWORD),
                ('th32ParentProcessID', wintypes.DWORD),
                ('pcPriClassBase', c.c_long),
                ('dwFlags', wintypes.DWORD),
                ('szExeFile', wintypes.WCHAR * 260),
            ]

        kernel32 = c.windll.kernel32
        snap = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
        if snap in (0, -1, c.c_void_p(-1).value):
            return found
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = c.sizeof(PROCESSENTRY32W)
            ok = kernel32.Process32FirstW(snap, c.byref(entry))
            proc_map = {
                'splayer-next.exe': 'SPlayer-Next',
                'splayer.exe': 'SPlayer-Next',
                'cloudmusic.exe': '网易云音乐',
                'qqmusic.exe': 'QQ音乐',
                'kugou.exe': '酷狗音乐',
                'kgmusic.exe': '酷狗音乐',
                'spotify.exe': 'Spotify',
            }
            while ok:
                exe = str(entry.szExeFile or '').strip().lower()
                player = proc_map.get(exe)
                if player:
                    found.add(player)
                ok = kernel32.Process32NextW(snap, c.byref(entry))
        finally:
            kernel32.CloseHandle(snap)
    except Exception:
        pass
    return found


def _detect_active_player(host=None):
    """Detect the user's currently active music player without performing any network I/O."""
    if isinstance(host, dict):
        try:
            getter = host.get('get_active_player')
            if callable(getter):
                player = _normalize_player_name(getter())
                if player:
                    return player
        except Exception:
            pass
        try:
            track_fn = host.get('get_current_track')
            if callable(track_fn):
                track = track_fn()
                if isinstance(track, dict) and str(track.get('title') or '').strip():
                    plat = str(track.get('platform') or '').strip()
                    if plat and plat != '其他':
                        player = _normalize_player_name(plat)
                        if player:
                            return player
        except Exception:
            pass
    try:
        ext_mod = _ext_manager_module()
        if ext_mod is not None:
            splayer = getattr(ext_mod, '_SPLAYER', None)
            bridge = splayer.get('bridge') if isinstance(splayer, dict) else None
            if bridge is not None:
                status = bridge.status() if callable(getattr(bridge, 'status', None)) else {}
                if isinstance(status, dict) and status.get('online'):
                    return 'SPlayer-Next'
            status_fn = getattr(ext_mod, 'splayer_direct_status', None)
            if callable(status_fn):
                st = status_fn()
                if isinstance(st, dict) and st.get('online'):
                    return 'SPlayer-Next'
        panel = _host_panel(host)
        if panel is not None:
            combo = getattr(panel, 'player_combo', None)
            if combo is not None and callable(getattr(combo, 'currentText', None)):
                player = _normalize_player_name(combo.currentText())
                if player:
                    return player
    except Exception:
        pass
    running = _running_players()
    for player in ('SPlayer-Next', '网易云音乐', 'QQ音乐', '酷狗音乐', 'Spotify'):
        if player in running:
            return player
    return ''


def _splayer_mcp_config():
    candidates = []
    if os.name != 'nt':
        root = (Path.home() / 'Library/Application Support' if sys.platform == 'darwin'
                else Path(os.getenv('XDG_CONFIG_HOME') or Path.home() / '.config'))
        for name in ('SPlayer-Next', 'splayer-next'):
            candidates.append(root / name / 'app-data/config/settings.json')
    appdata = os.environ.get('APPDATA', '')
    if appdata:
        candidates.append(Path(appdata) / 'SPlayer-Next' / 'app-data' / 'config' / 'settings.json')
    candidates.append(Path(r'D:\S\SPlayer-Next\UserData\app-data\config\settings.json'))
    local = os.environ.get('LOCALAPPDATA', '')
    if local:
        candidates.append(Path(local) / 'SPlayer-Next' / 'app-data' / 'config' / 'settings.json')
    for path in candidates:
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding='utf-8'))
            mcp = data.get('mcp') if isinstance(data, dict) else None
            if not isinstance(mcp, dict) or not mcp.get('enabled'):
                continue
            port = int(mcp.get('port') or 14559)
            if not 1 <= port <= 65535:
                continue
            return {'port': port, 'access_key': str(mcp.get('accessKey') or '')}
        except Exception:
            continue
    return None


def _mcp_parse_body(response):
    ctype = str(response.headers.get('Content-Type') or '').lower()
    if 'text/event-stream' in ctype:
        last = {}
        for line in response.text.splitlines():
            line = line.strip()
            if line.startswith('data:'):
                raw = line[5:].strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                    if isinstance(obj, dict) and ('result' in obj or 'error' in obj):
                        last = obj
                except Exception:
                    continue
        return last
    if not response.text.strip():
        return {}
    try:
        obj = response.json()
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _extract_mcp_songs(result):
    items = []
    if not isinstance(result, dict):
        return items
    candidates = []
    structured = result.get('structuredContent')
    if structured is not None:
        candidates.append(structured)
    for block in (result.get('content') or []):
        if isinstance(block, dict) and isinstance(block.get('text'), str):
            try:
                candidates.append(json.loads(block['text']))
            except Exception:
                continue

    def collect(obj):
        if isinstance(obj, list):
            for entry in obj:
                if isinstance(entry, dict) and any(k in entry for k in ('id', 'songId', 'trackId', 'mid', 'songmid', 'name', 'title')):
                    items.append(entry)
        elif isinstance(obj, dict):
            for key in ('songs', 'tracks', 'list', 'items', 'results', 'data'):
                val = obj.get(key)
                if isinstance(val, (list, dict)):
                    collect(val)

    for candidate in candidates:
        collect(candidate)
    return items


def _mcp_best_song(title, artist, songs):
    best_song, best_score = None, -1.0
    for song in songs:
        name = song.get('title') or song.get('name') or song.get('songName') or ''
        raw_artists = song.get('artists') or song.get('artist') or song.get('singer') or []
        if isinstance(raw_artists, str):
            artists = [raw_artists]
        elif isinstance(raw_artists, dict):
            artists = [raw_artists.get('name', '')]
        elif isinstance(raw_artists, list):
            artists = [a.get('name') if isinstance(a, dict) else str(a) for a in raw_artists if a]
        else:
            artists = []
        score = _song_score(title, artist, name, artists)
        if score > best_score:
            best_song, best_score = song, score
    return best_song if best_score >= (115 if _norm_text(artist) else 100) else None


def _mcp_track_args(best_song, p_props):
    play_args = {}
    raw_id = best_song.get('id') or best_song.get('songId') or best_song.get('trackId') or best_song.get('mid') or best_song.get('songmid')
    raw_source = best_song.get('source') or best_song.get('platform') or best_song.get('provider')
    if p_props:
        for key in ('track', 'song'):
            if key in p_props and isinstance(p_props[key], dict) and p_props[key].get('type', 'object') == 'object':
                play_args[key] = best_song
        if not play_args:
            for key in ('id', 'songId', 'trackId', 'song_id', 'track_id'):
                if key in p_props and raw_id is not None:
                    prop_type = (p_props[key] or {}).get('type') if isinstance(p_props[key], dict) else ''
                    play_args[key] = str(raw_id) if prop_type == 'string' else raw_id
                    break
            for key in ('source', 'platform', 'provider'):
                if key in p_props and raw_source:
                    play_args[key] = raw_source
                    break
            for key in ('title', 'name', 'artist', 'artists', 'album', 'cover', 'duration', 'mid', 'songmid'):
                if key in p_props and key in best_song and key not in play_args:
                    play_args[key] = best_song[key]
    else:
        if raw_id is not None:
            play_args['id'] = raw_id
        if raw_source:
            play_args['source'] = raw_source
    return play_args


def _splayer_mcp_play(title, artist, post_platform=''):
    track = dict(song_title=title, artist=artist, platform=post_platform)
    return _splayer_mcp_play_playlist([track])[0]


def _splayer_mcp_play_playlist(tracks, cancel=None):
    """One loopback session. Only retry a different engine if nothing started."""
    tracks = tracks[:20]
    total = len(tracks)
    queued = 0
    cfg = _splayer_mcp_config()
    if not cfg or not total:
        return False, 0, total
    try:
        import requests
    except Exception:
        return False, 0, total
    url = 'http://127.0.0.1:%d/mcp' % cfg['port']
    headers = {
        'Content-Type': 'application/json',
        'Accept': 'application/json, text/event-stream',
    }
    if cfg.get('access_key'):
        headers['Authorization'] = 'Bearer ' + cfg['access_key']
    session = requests.Session()
    session.trust_env = False
    try:
        def rpc(req_id, method, params=None):
            if cancel is not None and cancel.is_set():
                raise InterruptedError()
            body = {'jsonrpc': '2.0', 'method': method}
            if req_id is not None:
                body['id'] = req_id
            if params is not None:
                body['params'] = params
            resp = session.post(url, json=body, headers=headers, timeout=(1.5, 4.0),
                                proxies={'http': None, 'https': None}, allow_redirects=False)
            sid = resp.headers.get('Mcp-Session-Id') or resp.headers.get('mcp-session-id')
            if sid:
                headers['Mcp-Session-Id'] = sid
            if resp.status_code not in (200, 202):
                return {}
            return _mcp_parse_body(resp)

        init = rpc(1, 'initialize', {
            'protocolVersion': '2025-03-26',
            'capabilities': {},
            'clientInfo': {'name': 'LimbusLyric-Community', 'version': '1.4.0'},
        })
        if not init or init.get('error'):
            return False, 0, total
        rpc(None, 'notifications/initialized', {})

        tools_resp = rpc(2, 'tools/list', {})
        tools = {}
        for tool in ((tools_resp.get('result') or {}).get('tools') or []):
            if isinstance(tool, dict) and tool.get('name'):
                schema = tool.get('inputSchema') or {}
                props = schema.get('properties') if isinstance(schema, dict) else {}
                tools[tool['name']] = props if isinstance(props, dict) else {}

        search_tool = 'search_online_songs' if 'search_online_songs' in tools else (
            next((n for n in tools if 'search' in n and 'song' in n), 'search_online_songs'))
        play_tool = 'play_track' if 'play_track' in tools else (
            next((n for n in tools if 'play' in n and ('track' in n or 'song' in n)), 'play_track'))

        s_props = tools.get(search_tool, {})
        search_args = {}
        q_key = next((k for k in ('keyword', 'query', 'keywords', 'q', 'text') if k in s_props), 'keyword')
        if 'limit' in s_props:
            search_args['limit'] = 8
        elif 'pageSize' in s_props:
            search_args['pageSize'] = 8

        for i, track in enumerate(tracks):
            tool = 'add_to_queue' if queued else play_tool
            if queued and tool not in tools:
                break
            title = str(track.get('song_title') or '').strip()
            artist = str(track.get('artist') or '').strip()
            if not title:
                continue
            search_args[q_key] = (title + ' ' + artist).strip()
            resp = rpc(3 + 2*i, 'tools/call', {'name': search_tool, 'arguments': search_args})
            result = resp.get('result') or {}
            if resp.get('error') or result.get('isError'):
                continue
            best = _mcp_best_song(title, artist, _extract_mcp_songs(result))
            if not best:
                continue
            args = _mcp_track_args(best, tools.get(tool, {}))
            if not args:
                continue
            resp = rpc(4 + 2*i, 'tools/call', {'name': tool, 'arguments': args})
            result = resp.get('result')
            if not isinstance(result, dict) or resp.get('error') or result.get('isError'):
                continue
            details = result.get('structuredContent') or result
            if isinstance(details, dict) and (details.get('success') is False or details.get('ok') is False):
                continue
            queued += 1
    except Exception:
        # A disconnected MCP must not start a second player over an existing queue.
        pass
    finally:
        try:
            session.close()
        except Exception:
            pass
    return bool(queued), queued, total


def _search_netease(query, title, artist):
    try:
        headers = {
            'Referer': 'https://music.163.com/',
            'User-Agent': BROWSER_UA,
            'Accept': 'application/json, text/plain, */*',
        }
        endpoints = (
            'https://music.163.com/api/search/get',
            'https://music.163.com/api/search/get/web',
        )
        for endpoint in endpoints:
            try:
                with _http_request(
                        'GET', endpoint,
                        params={'s': query, 'type': 1, 'offset': 0, 'limit': 8},
                        headers=headers, timeout=3.5) as response:
                    if response.status_code != 200:
                        continue
                    data = response.json()
                songs = (((data or {}).get('result') or {}).get('songs') or [])
                best, best_score = '', -1.0
                for song in songs:
                    if not isinstance(song, dict):
                        continue
                    ident = song.get('id')
                    if not isinstance(ident, (int, str)):
                        continue
                    artists = []
                    for entry in (song.get('artists') or song.get('ar') or []):
                        if isinstance(entry, dict):
                            artists.append(entry.get('name') or '')
                        elif entry:
                            artists.append(str(entry))
                    score = _song_score(title, artist, song.get('name') or song.get('title') or '', artists)
                    if score > best_score:
                        best, best_score = str(ident), score
                if re.fullmatch(r'[0-9]{1,20}', best):
                    return best
            except Exception:
                continue
    except Exception:
        return ''
    return ''


def _search_qq(query, title, artist):
    try:
        headers = {
            'Referer': 'https://y.qq.com/',
            'User-Agent': BROWSER_UA,
            'Accept': 'application/json, text/plain, */*',
        }
        songs = []
        try:
            musicu_payload = {
                'comm': {'ct': 11, 'cv': '1003006'},
                'req': {
                    'module': 'music.search.SearchCgiService',
                    'method': 'DoSearchForQQMusicDesktop',
                    'param': {'query': query, 'num_per_page': 8, 'page_num': 1, 'search_type': 0},
                },
            }
            with _http_request('POST', 'https://u.y.qq.com/cgi-bin/musicu.fcg',
                               json=musicu_payload, headers=headers, timeout=3.5) as resp:
                if resp.status_code == 200:
                    data = resp.json()
                    songs = (((((data or {}).get('req') or {}).get('data') or {}).get('body') or {}).get('song') or {}).get('list') or []
        except Exception:
            songs = []
        if not songs:
            try:
                with _http_request(
                        'GET', 'https://c.y.qq.com/soso/fcgi-bin/client_search_cp',
                        params={'w': query, 'format': 'json', 'n': 8, 'p': 1},
                        headers=headers, timeout=3.5) as response:
                    if response.status_code == 200:
                        data = response.json()
                        songs = (((data or {}).get('data') or {}).get('song') or {}).get('list') or []
            except Exception:
                songs = []
        best, best_score = '', -1.0
        for song in songs:
            if not isinstance(song, dict):
                continue
            mid = song.get('songmid') or song.get('mid')
            if not isinstance(mid, str):
                continue
            singers = []
            for entry in (song.get('singer') or []):
                if isinstance(entry, dict):
                    singers.append(entry.get('name') or '')
                elif entry:
                    singers.append(str(entry))
            score = _song_score(title, artist, song.get('songname') or song.get('title') or song.get('name') or '',
                                singers)
            if score > best_score:
                best, best_score = mid, score
        if re.fullmatch(r'[A-Za-z0-9]{1,40}', best):
            return best
    except Exception:
        return ''
    return ''


def _web_search_url(platform, query):
    if platform == 'qq':
        return 'https://y.qq.com/n/ryqq/search?w=' + quote(query)
    if platform == 'kugou':
        return 'https://www.kugou.com/yy/html/search.html#searchType=song&searchKeyWord=' + quote(query)
    if platform == 'spotify':
        return 'https://open.spotify.com/search/' + quote(query)
    if platform == 'apple':
        return 'https://music.apple.com/search?term=' + quote(query)
    return 'https://music.163.com/#/search/m/?s=' + quote(query)


def _netease_desktop_url(song_id):
    payload = base64.urlsafe_b64encode(
        json.dumps({'type': 'song', 'id': str(song_id), 'cmd': 'play'}, separators=(',', ':')).encode('utf-8')
    ).decode('ascii')
    return 'orpheus://' + payload


def _qq_desktop_url(song_mid):
    payload = quote(
        json.dumps({'song': [{'type': 0, 'songmid': str(song_mid)}], 'action': 'play'}, separators=(',', ':')),
        safe='')
    return 'qqmusic://qq.com/media/playSonglist?p=' + payload


def _resolve_listen_target(title, artist, post_platform, pref_player, host=None, active_player=''):
    """Resolve seamless in-app playback or whitelisted deep-link/web URL (worker-thread safe)."""
    title = str(title or '').strip()
    artist = str(artist or '').strip()
    query = (title + ' ' + artist).strip()
    if pref_player == '自动匹配':
        pref = '跟随当前播放器'
    else:
        pref = pref_player if pref_player in PLAYER_PREFS else '跟随当前播放器'
    installed = {scheme: _protocol_installed(scheme)
                 for scheme in ('orpheus', 'qqmusic', 'kugou', 'spotify')}
    running = _running_players()
    splayer_ready = ('SPlayer-Next' in running) or bool(_splayer_mcp_config())
    web_map = {
        '网易云音乐': 'netease', 'QQ音乐': 'qq', '酷狗音乐': 'kugou',
        'Spotify': 'spotify', 'Apple Music': 'apple',
    }
    web_labels = {
        'netease': '网易云音乐', 'qq': 'QQ音乐', 'kugou': '酷狗音乐',
        'spotify': 'Spotify', 'apple': 'Apple Music',
    }
    post_canonical = _normalize_player_name(post_platform)
    web_key = web_map.get(post_canonical, 'netease')

    if pref == '网页直达':
        return {
            'played': False,
            'url': _web_search_url(web_key, query),
            'player': web_labels.get(web_key, '网易云音乐'),
            'explicit_web': True,
        }

    def is_installed_player(name):
        if name == 'SPlayer-Next':
            return splayer_ready or (isinstance(host, dict) and callable(host.get('play_in_splayer')))
        if name == '网易云音乐':
            return installed['orpheus'] or ('网易云音乐' in running)
        if name == 'QQ音乐':
            return installed['qqmusic'] or ('QQ音乐' in running)
        if name == '酷狗音乐':
            return installed['kugou'] or ('酷狗音乐' in running)
        if name == 'Spotify':
            return installed['spotify'] or ('Spotify' in running)
        return False

    if pref == '跟随当前播放器':
        target = _normalize_player_name(active_player)
        if not target and post_canonical and is_installed_player(post_canonical):
            target = post_canonical
        if not target:
            for candidate in ('SPlayer-Next', '网易云音乐', 'QQ音乐', '酷狗音乐', 'Spotify'):
                if is_installed_player(candidate):
                    target = candidate
                    break
        if not target:
            target = post_canonical or '网易云音乐'
    else:
        target = pref

    if target == 'SPlayer-Next':
        played = False
        msg = ''
        if isinstance(host, dict) and callable(host.get('play_in_splayer')):
            try:
                res = host['play_in_splayer'](title, artist, post_platform)
                if res is True:
                    played = True
                elif isinstance(res, dict) and (res.get('played') or res.get('ok')):
                    played = True
                    msg = str(res.get('msg') or res.get('message') or '')
            except Exception:
                played = False
        if not played:
            played = _splayer_mcp_play(title, artist, post_platform)
        if played:
            return {
                'played': True,
                'player': 'SPlayer-Next',
                'msg': msg or ('已在 SPlayer-Next 无缝播放《%s》' % title),
            }
        # Fallback if SPlayer-Next bridge/MCP is unreachable
        if installed['orpheus']:
            target = '网易云音乐'
        elif installed['qqmusic']:
            target = 'QQ音乐'
        else:
            return {
                'played': False,
                'url': _web_search_url(web_key, query),
                'player': web_labels.get(web_key, '网易云音乐'),
            }

    if target == '网易云音乐':
        ident = _search_netease(query, title, artist)
        if ident:
            if installed['orpheus']:
                return {'played': False, 'url': _netease_desktop_url(ident), 'player': '网易云音乐'}
            return {'played': False, 'url': 'https://music.163.com/#/song?id=' + ident, 'player': '网易云音乐'}
        return {'played': False, 'url': _web_search_url('netease', query), 'player': '网易云音乐'}

    if target == 'QQ音乐':
        mid = _search_qq(query, title, artist)
        if mid:
            if installed['qqmusic']:
                return {'played': False, 'url': _qq_desktop_url(mid), 'player': 'QQ音乐'}
            return {'played': False, 'url': 'https://y.qq.com/n/ryqq/songDetail/' + mid, 'player': 'QQ音乐'}
        return {'played': False, 'url': _web_search_url('qq', query), 'player': 'QQ音乐'}

    if target == 'Spotify':
        if installed['spotify']:
            return {'played': False, 'url': 'spotify:search:' + quote(query), 'player': 'Spotify'}
        return {'played': False, 'url': _web_search_url('spotify', query), 'player': 'Spotify'}

    if target == '酷狗音乐':
        return {'played': False, 'url': _web_search_url('kugou', query), 'player': '酷狗音乐'}

    if target == 'Apple Music':
        return {'played': False, 'url': _web_search_url('apple', query), 'player': 'Apple Music'}

    return {'played': False, 'url': _web_search_url('netease', query), 'player': '网易云音乐'}


def _resolve_song_url(title, artist, post_platform, pref_player):
    """Compatibility helper returning (url, player_label) for whitelisted URL playback."""
    res = _resolve_listen_target(title, artist, post_platform, pref_player)
    return str(res.get('url') or ''), str(res.get('player') or '网易云音乐')


def _open_listen_url(url):
    """Open a strictly allowlisted listen URL while preserving Base64 case for orpheus://."""
    url_str = str(url or '').strip()
    if not url_str or re.search(r'[\x00-\x20\x7f"<>`]', url_str):
        return False, ''
    scheme = urlsplit(url_str).scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        return False, ''
    if scheme == 'orpheus':
        if not re.fullmatch(r'orpheus://[A-Za-z0-9_=-]{4,512}', url_str):
            return False, ''
        if os.name == 'nt' and hasattr(os, 'startfile'):
            try:
                os.startfile(url_str)
                return True, scheme
            except OSError:
                return False, scheme
    try:
        qurl = C.QUrl(url_str)
        if qurl.scheme().lower() in ALLOWED_SCHEMES and qurl.isValid() and not qurl.isEmpty():
            return bool(G.QDesktopServices.openUrl(qurl)), scheme
    except Exception:
        return False, scheme
    return False, scheme


def _playlist_caption(track):
    return ' - '.join(str(v) for v in (track.get('song_title'), track.get('artist')) if v)


def _clip_duration(path):
    """Best effort for command-line players. Completion always uses process exit."""
    probe = shutil.which('ffprobe')
    if probe:
        try:
            seconds = subprocess.check_output(
                [probe, '-v', 'error', '-protocol_whitelist', 'file', '-show_entries', 'format=duration',
                 '-of', 'default=noprint_wrappers=1:nokey=1', str(path)],
                stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
            return max(0, int(float(seconds) * 1000))
        except (OSError, ValueError, OverflowError, subprocess.SubprocessError):
            pass
    return 0


def _fetch_clip(base, track, folder, cancel):
    # Only the current post's same-origin audio resource; never forward a session.
    route = '/posts/%d?audio=1' % int(track['post_id'])
    path = track.get('audio_url')
    if path not in (route, '/app/api/community' + route):
        raise ValueError('invalid audio path')
    with _http_request('GET', _resource_url(base, path), headers={'User-Agent': USER_AGENT},
                       timeout=(4, 15), stream=True, allow_redirects=False) as response:
        mime = response.headers.get('Content-Type', '').split(';')[0].strip().lower()
        ext = {'audio/mpeg': 'mp3', 'audio/mp4': 'm4a'}.get(mime)
        if response.status_code != 200 or not ext or cancel.is_set():
            raise ValueError('audio unavailable')
        dest = folder / ('track.' + ext)
        with dest.open('xb') as out:
            for chunk in response.iter_content(65536):
                if cancel.is_set() or out.tell() + len(chunk) > 12 * 1024 * 1024:
                    raise ValueError('cancelled or oversized audio')
                out.write(chunk)
            if not out.tell():
                raise ValueError('empty audio')
    duration = _clip_duration(dest) if os.name != 'nt' and not cancel.is_set() else 0
    return dest, duration


def _playlist_worker(results, cancel, base, tracks, folder):
    # Per-job mailbox and directory: stale downloads cannot replace the live clip.
    try:
        if folder is None:
            result = _splayer_mcp_play_playlist(tracks, cancel)
        else:
            result = _fetch_clip(base, tracks[0], folder, cancel)
    except Exception:
        result = None
    finally:
        if cancel.is_set() and folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
    results.put(result)


def _mci(command):
    import ctypes
    buf = ctypes.create_unicode_buffer(256)
    error = ctypes.windll.winmm.mciSendStringW(command, buf, len(buf), None)
    if error:
        raise OSError(error, 'MCI')
    return buf.value.strip()


class _ClipPlayer:
    """Native MCI on Windows, otherwise one local player process per clip."""
    def __init__(self):
        self.program = None
        self.proc = None
        self.opened = False
        self.paused = False
        self.length = self.position = 0

    def available(self):
        if os.name == 'nt':
            return True
        for name in ('ffplay', 'mpv', 'gst-play-1.0'):
            self.program = shutil.which(name)
            if self.program:
                self.kind = name
                return True
        return False

    def play(self, path, duration):
        self.path = path
        self.position = 0
        self.length = duration
        self.paused = False
        if os.name == 'nt':
            _mci('open "%s" type mpegvideo alias wuxian_pl' % path)
            self.opened = True
            _mci('set wuxian_pl time format milliseconds')
            self.length = int(_mci('status wuxian_pl length'))
            if self.length <= 0:
                raise ValueError('invalid length')
            _mci('play wuxian_pl')
        else:
            self._launch(0)

    def _launch(self, ms):
        if self.kind == 'ffplay':
            args = ['-nodisp', '-autoexit', '-loglevel', 'quiet', '-protocol_whitelist', 'file']
            if ms:
                args += ['-ss', '%.3f' % (ms / 1000)]
        elif self.kind == 'mpv':
            args = ['--no-config', '--no-video', '--really-quiet', '--start=%.3f' % (ms / 1000)]
        else:
            args = ['--quiet']
        self.proc = subprocess.Popen([self.program, *args, str(self.path)], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.started = time.monotonic() - ms / 1000

    def pause_or_resume(self):
        if self.opened:
            if self.paused:
                try:
                    _mci('resume wuxian_pl')
                except OSError:
                    _mci('play wuxian_pl')
            else:
                _mci('pause wuxian_pl')
        elif self.proc:
            if self.paused:
                self.proc.send_signal(signal.SIGCONT)
                self.started = time.monotonic() - self.position / 1000
            else:
                self.proc.send_signal(signal.SIGSTOP)
                self.position = int(1000 * (time.monotonic() - self.started))
        self.paused = not self.paused

    def seek(self, ms):
        ms = min(ms, max(0, self.length - 1))
        if self.opened:
            _mci('seek wuxian_pl to %d' % ms)
            if not self.paused:
                _mci('play wuxian_pl')
        elif self.proc and self.kind != 'gst-play-1.0':
            self.stop()
            self._launch(ms)
            if self.paused:
                self.proc.send_signal(signal.SIGSTOP)
        self.position = ms

    def ended(self):
        if self.paused:
            return False
        if self.opened:
            self.position = int(_mci('status wuxian_pl position'))
            if _mci('status wuxian_pl mode') == 'stopped':
                if self.position + 500 < self.length:
                    raise OSError('early stop')
                return True
        elif self.proc:
            self.position = int(1000 * (time.monotonic() - self.started))
            status = self.proc.poll()
            if status is not None:
                if status or self.position < 300:
                    raise OSError('player failed')
                return True
        return False

    def stop(self):
        if self.opened:
            try:
                _mci('close wuxian_pl')
            except OSError:
                pass
            self.opened = False
        if self.proc:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait()
            self.proc = None


class _PlaylistDock:
    """Bottom dock for built-in playlist playback plus leaderboard playlist card."""
    MODES = (('order', '顺序'), ('repeat', '循环'), ('shuffle', '随机'))

    def __init__(self, plaza, box):
        self.plaza = plaza
        self.clip = _ClipPlayer()
        self.cancel = None
        self.results = queue.SimpleQueue()
        self.job_kind = ''
        self.job_folder = None
        self.temp_dirs = []
        self.tracks = []
        self.playlist = {}
        self.index = 0
        self.state = 'idle'
        self.paused = False
        self.mode = 'order'
        self.failed_streak = 0
        self.dragging = False
        self.queue_dialog = None
        self._splayer_total = 0
        self._timer = C.QTimer(plaza.dialog)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.poll)
        self.timer = self._timer

        dock = self

        class SeekSlider(W.QSlider):
            def __init__(self):
                super().__init__(C.Qt.Horizontal)
                self._pressed = False
                self.setRange(0, 1000)
                self.setSingleStep(5)
                self.setPageStep(50)

            def _value_at(self, x):
                span = self.maximum() - self.minimum()
                if span <= 0 or self.width() <= 0:
                    return self.minimum()
                ratio = max(0.0, min(1.0, float(x) / float(self.width())))
                return self.minimum() + int(round(span * ratio))

            def mousePressEvent(self, event):
                if event.button() == C.Qt.LeftButton and self.isEnabled():
                    self._pressed = True
                    dock.dragging = True
                    self.setSliderDown(True)
                    self.setValue(self._value_at(event.pos().x()))
                    dock._update_time_from_slider()
                    event.accept()
                    return
                super().mousePressEvent(event)

            def mouseMoveEvent(self, event):
                if self._pressed and (event.buttons() & C.Qt.LeftButton):
                    self.setValue(self._value_at(event.pos().x()))
                    dock._update_time_from_slider()
                    event.accept()
                    return
                super().mouseMoveEvent(event)

            def mouseReleaseEvent(self, event):
                if self._pressed and event.button() == C.Qt.LeftButton:
                    self._pressed = False
                    self.setSliderDown(False)
                    self.setValue(self._value_at(event.pos().x()))
                    dock.dragging = False
                    dock._seek_to_slider()
                    event.accept()
                    return
                super().mouseReleaseEvent(event)

        self.frame = W.QFrame()
        self.frame.setObjectName('playlistDock')
        box.addWidget(self.frame)
        self.frame.setVisible(False)
        outer = W.QVBoxLayout(self.frame)
        outer.setContentsMargins(14, 9, 14, 9)
        outer.setSpacing(7)

        top = W.QHBoxLayout()
        top.setSpacing(10)
        self.info_label = _label(top, '未在播放', 'playlistInfo', False)
        top.addStretch(1)
        self.time_label = _label(top, '00:00 / 00:00', 'playlistTime', False)
        self.close_btn = W.QPushButton('✕')
        self.close_btn.setObjectName('action')
        self.close_btn.setFixedWidth(34)
        self.close_btn.setToolTip('关闭内置连播')
        self.close_btn.setCursor(C.Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self.plaza.guard(self.close))
        top.addWidget(self.close_btn)
        outer.addLayout(top)

        self.slider = SeekSlider()
        self.slider.setEnabled(False)
        outer.addWidget(self.slider)

        controls = W.QHBoxLayout()
        controls.setSpacing(8)
        self.prev_btn = self._action_button(controls, '⏮ 上一首', self.prev_track)
        self.play_btn = self._action_button(controls, '▶ 播放', self.toggle_pause)
        self.next_btn = self._action_button(controls, '⏭ 下一首', self.next_track)
        self.mode_btn = self._action_button(controls, '顺序', self.cycle_mode)
        self.mode_btn.setToolTip('播放模式：顺序 / 循环 / 随机')
        self.queue_btn = self._action_button(controls, '队列', self.show_queue)
        controls.addStretch(1)
        outer.addLayout(controls)

    @staticmethod
    def _fmt_time(ms):
        seconds = max(0, int(ms or 0)) // 1000
        return '%02d:%02d' % (seconds // 60, seconds % 60)

    def _action_button(self, layout, text, fn, name='pill'):
        btn = W.QPushButton(text)
        btn.setObjectName(name)
        btn.setCursor(C.Qt.PointingHandCursor)
        btn.clicked.connect(self.plaza.guard(fn))
        layout.addWidget(btn)
        return btn

    def _start_timer(self):
        if not self._timer.isActive():
            self._timer.start(250)

    def _discard_dir(self, folder):
        if folder is None:
            return
        self.temp_dirs = [p for p in self.temp_dirs if p != folder]
        try:
            shutil.rmtree(str(folder), ignore_errors=True)
        except Exception:
            pass

    def _purge_dirs(self):
        dirs = list(self.temp_dirs)
        self.temp_dirs = []
        for folder in dirs:
            try:
                shutil.rmtree(str(folder), ignore_errors=True)
            except Exception:
                pass

    def _stop_playback(self):
        if self.cancel is not None:
            self.cancel.set()
            self.cancel = None
        try:
            self.clip.stop()
        except Exception:
            pass
        try:
            self.clip.paused = False
        except Exception:
            pass
        self.state = 'idle'
        self.paused = False
        self.job_kind = ''
        if self.job_folder is not None:
            folder = self.job_folder
            self.job_folder = None
            self._discard_dir(folder)
        self._purge_dirs()
        self.results = queue.SimpleQueue()

    def _shutdown_playback(self, hide=True):
        self._stop_playback()
        self._refresh_play_button()
        try:
            self.slider.setEnabled(False)
            self.slider.setValue(0)
        except RuntimeError:
            pass
        if hide:
            self.frame.hide()

    def _launch_job(self, kind, base, job_tracks, folder=None):
        cancel = threading.Event()
        results = queue.SimpleQueue()
        self.cancel = cancel
        self.results = results
        self.job_kind = kind
        self.job_folder = folder
        threading.Thread(
            target=_playlist_worker,
            args=(results, cancel, base, job_tracks, folder),
            daemon=True,
            name='CommunityPlaylist',
        ).start()
        self._start_timer()

    def _refresh_play_button(self):
        if self.state == 'playing':
            text = '▶ 播放' if self.paused else '⏸ 暂停'
        else:
            text = '▶ 播放'
        self.play_btn.setText(text)

    def _update_info(self):
        if not self.tracks:
            self.info_label.setText('未在播放')
            self.info_label.setToolTip('')
            return
        idx = max(0, min(self.index, len(self.tracks) - 1))
        caption = _playlist_caption(self.tracks[idx]) or '未知曲目'
        text = '%d/%d · %s' % (idx + 1, len(self.tracks), caption)
        self.info_label.setText(text)
        self.info_label.setToolTip(text)

    def _update_time(self, position=None, length=None):
        if self.state == 'loading':
            self.time_label.setText('缓冲中…')
            return
        if length is None:
            length = int(getattr(self.clip, 'length', 0) or 0)
        if position is None:
            position = int(getattr(self.clip, 'position', 0) or 0)
        self.time_label.setText('%s / %s' % (self._fmt_time(position), self._fmt_time(length)))

    def _update_time_from_slider(self):
        if self.state != 'playing':
            return
        length = int(getattr(self.clip, 'length', 0) or 0)
        if length <= 0:
            return
        ms = int(length * self.slider.value() / 1000.0)
        self._update_time(ms, length)

    def _seek_to_slider(self):
        if self.state != 'playing':
            return
        length = int(getattr(self.clip, 'length', 0) or 0)
        if length <= 0:
            return
        ms = int(length * self.slider.value() / 1000.0)
        try:
            self.clip.seek(ms)
        except Exception:
            self.plaza.notice.setText('进度调整失败，请稍后再试。')
            return
        self._update_time(ms, length)

    def _find_start(self, tracks, start_track):
        if isinstance(start_track, int) and not isinstance(start_track, bool):
            if 0 <= start_track < len(tracks):
                return start_track
        if isinstance(start_track, str) and start_track:
            for i, track in enumerate(tracks):
                if str(track.get('song_title') or '') == start_track:
                    return i
        if isinstance(start_track, dict):
            pid = start_track.get('post_id')
            if pid is None:
                pid = start_track.get('id')
            title = start_track.get('song_title') or start_track.get('title')
            if pid is not None:
                for i, track in enumerate(tracks):
                    if str(track.get('post_id')) == str(pid):
                        return i
            if title:
                for i, track in enumerate(tracks):
                    if str(track.get('song_title') or '') == str(title):
                        return i
        return 0

    def _caption(self):
        if 0 <= self.index < len(self.tracks):
            return _playlist_caption(self.tracks[self.index]) or '当前歌曲'
        return '当前歌曲'

    def _period(self):
        return self._period_for(self.playlist)

    def card(self, playlist):
        if self.plaza.closed or not isinstance(playlist, dict):
            return
        tracks = list(playlist.get('tracks') or [])
        if not tracks:
            return
        inner = _card(self.plaza.listing)
        frame = inner.parentWidget()
        if frame is not None:
            frame.setObjectName('playlistCard')
            try:
                self.plaza.listing.removeWidget(frame)
                self.plaza.listing.insertWidget(0, frame)
            except Exception:
                pass
            try:
                frame.style().unpolish(frame)
                frame.style().polish(frame)
            except Exception:
                pass
        period_label = '本周' if self._period_for(playlist) == 'week' else '本月'
        title = str(playlist.get('title') or '').strip()
        heading = '🎧 ' + title if title else '🎧 ' + period_label + '热榜歌单'
        _label(inner, heading, 'song', False)
        likes = playlist.get('total_likes')
        if likes is None:
            likes = 0
            for track in tracks:
                try:
                    likes += int(track.get('like_count') or 0)
                except (TypeError, ValueError):
                    pass
        try:
            likes = int(likes or 0)
        except (TypeError, ValueError):
            likes = 0
        _label(inner, '共 %d 首 · 累计获赞 %d' % (len(tracks), likes), 'quiet', False)
        buttons = _row(inner)
        self.plaza.button(buttons, '▶ 一键连播歌单', lambda p=playlist: self.start(p), True)
        builtin_btn = self.plaza.button(buttons, '🎧 内置连播',
                                        lambda p=playlist: self.start(p, builtin=True))
        builtin_btn.setObjectName('pill')
        copy_btn = self.plaza.button(buttons, '📋 复制导入歌单', lambda ts=tracks: self.copy_tracks(ts))
        copy_btn.setObjectName('pill')

    def _period_for(self, playlist):
        period = str((playlist or {}).get('period') or '')
        if period in ('week', 'month'):
            return period
        title = str((playlist or {}).get('title') or '')
        if '本周' in title:
            return 'week'
        if '本月' in title:
            return 'month'
        return 'week' if getattr(self.plaza, 'tab', 0) == 3 else 'month'

    def copy_tracks(self, tracks):
        lines = [_playlist_caption(track) for track in (tracks or [])]
        lines = [line for line in lines if line]
        try:
            clipboard = W.QApplication.clipboard()
            if clipboard is None:
                raise RuntimeError('clipboard unavailable')
            clipboard.setText('\n'.join(lines))
        except Exception:
            self.plaza.notice.setText('复制失败，请重试。')
            return
        self.plaza.notice.setText('已复制 %d 首歌单曲目（歌名 - 歌手），可粘贴导入播放器。' % len(lines))

    def start(self, playlist, start_track=None, builtin=False):
        if self.plaza.closed:
            return
        tracks = list((playlist or {}).get('tracks') or [])
        if not tracks:
            self.plaza.notice.setText('该歌单暂无可播放曲目。')
            return
        start_index = self._find_start(tracks, start_track)
        self._stop_playback()
        self.frame.hide()
        self.playlist = dict(playlist)
        self.tracks = tracks
        self.index = start_index
        self.failed_streak = 0
        self.dragging = False
        self.slider.setValue(0)
        self.slider.setEnabled(False)
        self._refresh_play_button()
        self._update_info()
        self._update_time(0, 0)

        prefs = ''
        try:
            combo = getattr(self.plaza, 'prefs_combo', None)
            if combo is not None:
                prefs = combo.currentText()
        except Exception:
            prefs = ''
        if not builtin and _splayer_mcp_config() and prefs not in ('网易云音乐', 'QQ音乐', '酷狗音乐'):
            ordered_tracks = tracks[start_index:] + tracks[:start_index]
            self._start_splayer(ordered_tracks, len(tracks))
            return
        self._start_builtin(start_index)

    def _start_splayer(self, ordered_tracks, total):
        self.state = 'loading'
        self.frame.hide()
        self._splayer_total = total
        self.plaza.notice.setText('正在将热榜歌单导入 SPlayer-Next 队列…')
        self._launch_job('splayer', self.plaza.host['api_base'], ordered_tracks, None)

    def _start_builtin(self, start_index):
        self.index = start_index
        if not self.clip.available():
            self._stop_playback()
            self.frame.hide()
            period = self._period()
            url = 'https://aiwuxian.cc/app/#/community?playlist=%s&autoplay=1' % period
            opened, _ = _open_listen_url(url)
            if opened:
                self.plaza.notice.setText('当前设备未检测到内置播放器，已在浏览器打开热榜歌单网页连播。')
            else:
                self.plaza.notice.setText('当前设备未检测到内置播放器，请在浏览器打开 aiwuxian.cc 收听热榜歌单。')
            return
        self.frame.show()
        self.plaza.notice.setText('正在加载热榜歌单：%d/%d · %s' % (
            self.index + 1, len(self.tracks), self._caption()))
        self._load_current()

    def _load_current(self):
        if not self.tracks:
            return
        if not 0 <= self.index < len(self.tracks):
            self.index = 0
        self._stop_playback()
        self.frame.show()
        self.state = 'loading'
        self.paused = False
        self.dragging = False
        self.slider.setEnabled(False)
        self.slider.setValue(0)
        self._refresh_play_button()
        self._update_info()
        self._update_time(0, 0)
        try:
            folder = Path(tempfile.mkdtemp(prefix='wuxian_pl_'))
        except Exception:
            self._shutdown_playback(hide=True)
            self.plaza.notice.setText('无法创建临时目录，内置连播已停止。')
            return
        self.temp_dirs.append(folder)
        track = self.tracks[self.index]
        self._launch_job('clip', self.plaza.host['api_base'], [track], folder)

    def _next_index(self):
        n = len(self.tracks)
        if n <= 0:
            return None
        if self.mode == 'shuffle':
            if n == 1:
                return 0
            choices = [i for i in range(n) if i != self.index]
            return random.choice(choices)
        nxt = self.index + 1
        if nxt >= n:
            return 0 if self.mode == 'repeat' else None
        return nxt

    def prev_track(self):
        if not self.tracks:
            return
        self.failed_streak = 0
        self.index = (self.index - 1) % len(self.tracks)
        self._load_current()

    def next_track(self):
        if not self.tracks:
            return
        nxt = self._next_index()
        if nxt is None:
            self.plaza.notice.setText('已是歌单最后一首。')
            return
        self.failed_streak = 0
        self.index = nxt
        self._load_current()

    def cycle_mode(self):
        keys = [key for key, _ in self.MODES]
        try:
            pos = keys.index(self.mode)
        except ValueError:
            pos = 0
        self.mode, label = self.MODES[(pos + 1) % len(self.MODES)]
        self.mode_btn.setText(label)
        self.plaza.notice.setText('播放模式已切换：' + label)

    def toggle_pause(self):
        if self.state != 'playing':
            return
        try:
            self.clip.pause_or_resume()
        except Exception:
            self.plaza.notice.setText('暂停或继续播放失败，请稍后再试。')
            return
        self.paused = bool(getattr(self.clip, 'paused', False))
        self._refresh_play_button()

    def poll(self):
        if self.plaza.closed:
            self._timer.stop()
            return
        self._poll_result()
        if self.state == 'playing':
            self._poll_clip()
        if self.state not in ('loading', 'playing') and self._timer.isActive():
            self._timer.stop()

    def _poll_result(self):
        try:
            result = self.results.get_nowait()
        except queue.Empty:
            return
        except Exception:
            return
        kind = self.job_kind
        if kind == 'splayer':
            self.job_kind = ''
            self.cancel = None
            ok, queued, total = False, 0, 0
            if isinstance(result, tuple) and len(result) >= 3:
                ok, queued, total = bool(result[0]), int(result[1] or 0), int(result[2] or 0)
            if ok and queued >= 1:
                total = total or self._splayer_total or len(self.tracks)
                self.state = 'idle'
                self.frame.hide()
                self.plaza.notice.setText(
                    '已将热榜 %d/%d 首导入 SPlayer-Next 队列连播（联动悬浮歌词）' % (queued, total))
                return
            self.state = 'idle'
            self._start_builtin(self.index)
            return
        if kind != 'clip':
            return
        self.job_kind = ''
        folder = self.job_folder
        self.job_folder = None
        if not isinstance(result, tuple) or len(result) < 2:
            if folder is not None:
                self._discard_dir(folder)
            self._fail_track('《%s》暂无在线试听音源，已跳过。' % self._caption())
            return
        path, duration = result[0], result[1]
        try:
            self.clip.play(path, duration)
        except Exception:
            if folder is not None:
                self._discard_dir(folder)
            self._fail_track('《%s》播放失败，已跳过。' % self._caption())
            return
        self.failed_streak = 0
        self.state = 'playing'
        self.paused = False
        self.slider.setEnabled(True)
        self.slider.setValue(0)
        self._refresh_play_button()
        self._update_time(0)
        self.plaza.notice.setText('内置连播中：%d/%d · %s' % (
            self.index + 1, len(self.tracks), self._caption()))

    def _poll_clip(self):
        if self.state != 'playing':
            return
        try:
            ended = self.clip.ended()
        except Exception:
            self._fail_track('《%s》播放失败，已跳过。' % self._caption())
            return
        length = int(getattr(self.clip, 'length', 0) or 0)
        position = int(getattr(self.clip, 'position', 0) or 0)
        if length > 0:
            position = min(max(position, 0), length)
        if not self.dragging:
            if length > 0:
                self.slider.setValue(int(round(1000.0 * position / length)))
            self._update_time(position, length)
        if not ended:
            return
        nxt = self._next_index()
        if nxt is None:
            self._shutdown_playback(hide=True)
            self.plaza.notice.setText('热榜歌单已按顺序播放完毕。')
            return
        self.index = nxt
        self._load_current()

    def _fail_track(self, message):
        try:
            self.clip.stop()
        except Exception:
            pass
        self.state = 'idle'
        self.paused = False
        self.job_kind = ''
        self._refresh_play_button()
        self.slider.setEnabled(False)
        if self.job_folder is not None:
            folder = self.job_folder
            self.job_folder = None
            self._discard_dir(folder)
        self.failed_streak += 1
        if self.failed_streak >= max(1, len(self.tracks)):
            self._shutdown_playback(hide=True)
            self.plaza.notice.setText('当前榜单暂未找到可在线试听的音源，可点击单曲「一键收听」在原平台播放')
            return
        self.plaza.notice.setText(message)
        nxt = self._next_index()
        if nxt is None:
            self._shutdown_playback(hide=True)
            return
        self.index = nxt
        self._load_current()

    def show_queue(self):
        if not self.tracks:
            return
        dlg, box = self.plaza.popup('热榜歌单队列', 560, 480)
        area, inner = _scroll(box)
        for i, track in enumerate(list(self.tracks)):
            current = i == self.index
            row_frame = W.QFrame()
            row_frame.setObjectName('track' if current else 'playlistQueueRow')
            inner.addWidget(row_frame)
            line = W.QHBoxLayout(row_frame)
            line.setContentsMargins(10, 7, 10, 7)
            line.setSpacing(8)
            caption = _playlist_caption(track) or '未知曲目'
            label = '%02d%s  %s' % (i + 1, '  ▶ 正在播放' if current else '', caption)
            btn = W.QPushButton(label)
            btn.setObjectName('primary' if current else 'pill')
            btn.setCursor(C.Qt.PointingHandCursor)
            btn.setToolTip('点击立即切换播放')
            btn.clicked.connect(self.plaza.guard(lambda idx=i, d=dlg: self._queue_select(idx, d)))
            line.addWidget(btn, 1)
            platform_btn = W.QPushButton('原平台听完整版')
            platform_btn.setObjectName('action')
            platform_btn.setCursor(C.Qt.PointingHandCursor)
            platform_btn.clicked.connect(self.plaza.guard(lambda t=track: self._open_original(t)))
            line.addWidget(platform_btn)
        self.queue_dialog = dlg

        def cleared(*_):
            if self.queue_dialog is dlg:
                self.queue_dialog = None
        dlg.finished.connect(cleared)

    def _queue_select(self, index, dlg):
        try:
            dlg.close()
        except RuntimeError:
            pass
        if not 0 <= index < len(self.tracks):
            return
        self.failed_streak = 0
        self.index = index
        self._load_current()

    def _open_original(self, track):
        title = str(track.get('song_title') or '').strip()
        artist = str(track.get('artist') or '').strip()
        platform = str(track.get('platform') or '网易云音乐')
        canonical = _normalize_player_name(platform) or '网易云音乐'
        web_key = {
            '网易云音乐': 'netease', 'QQ音乐': 'qq', '酷狗音乐': 'kugou',
            'Spotify': 'spotify', 'Apple Music': 'apple',
        }.get(canonical, 'netease')
        query = (title + ' ' + artist).strip()
        url = _web_search_url(web_key, query)
        opened, _ = _open_listen_url(url)
        if opened:
            self.plaza.notice.setText('已在浏览器打开%s搜索《%s》完整版。' % (platform, title))
        else:
            self.plaza.notice.setText('未能打开原平台，请稍后再试。')

    def close(self):
        self._timer.stop()
        if self.queue_dialog is not None:
            try:
                self.queue_dialog.close()
            except RuntimeError:
                pass
            self.queue_dialog = None
        self._stop_playback()
        try:
            self.clip.stop()
        except Exception:
            pass
        for folder in list(self.temp_dirs):
            try:
                shutil.rmtree(str(folder), ignore_errors=True)
            except Exception:
                pass
        self.temp_dirs = []
        self.tracks = []
        self.playlist = {}
        self.index = 0
        self.failed_streak = 0
        self.dragging = False
        self.state = 'idle'
        self.paused = False
        try:
            self.slider.setValue(0)
            self.slider.setEnabled(False)
            self.info_label.setText('未在播放')
            self.time_label.setText('00:00 / 00:00')
            self._refresh_play_button()
            self.frame.hide()
        except RuntimeError:
            pass


class Plaza:
    def __init__(self, host):
        global _HISTORY
        self.host = host
        self.path = Path(host['config_dir']) / 'session.json'
        self.prefs_path = Path(host['config_dir']) / 'prefs.json'
        self.token = _session(self.path)
        self.profile = None
        self.palette = _host_palette(self.host)
        self._qss = build_style(self.palette)
        self.results = queue.SimpleQueue()
        self.avatar_cache = OrderedDict()
        self.avatar_pending = {}
        self.avatar_results = queue.SimpleQueue()
        self.cover_cache = OrderedDict()
        self.cover_pending = {}
        self.cover_results = queue.SimpleQueue()
        self.listen_results = queue.SimpleQueue()
        self.listen_inflight = 0
        self.avatar_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix='CommunityAvatar')
        self.pending = {}
        self.inflight = set()
        self._comment_drawers = {}
        self._open_comments = set()
        self.closed = False
        self.serial = self.tab = 0
        self.dialog = _DarkDialog(palette=self.palette)
        self.dialog.setWindowTitle('巴士乐友广场')
        self.dialog.setWindowFlags(
            C.Qt.Window | C.Qt.WindowTitleHint | C.Qt.WindowMinimizeButtonHint |
            C.Qt.WindowMaximizeButtonHint | C.Qt.WindowCloseButtonHint)
        self.dialog.setAttribute(C.Qt.WA_DeleteOnClose)
        self.dialog.setStyleSheet(self._qss)
        self.dialog.resize(880, 700)
        self.dialog.setMinimumSize(760, 560)
        self.dialog.finished.connect(self.shutdown)
        self.timer = C.QTimer(self.dialog)
        self.timer.timeout.connect(self.poll)
        self.avatar_timer = C.QTimer(self.dialog)
        self.avatar_timer.timeout.connect(self.poll_avatars)
        self.listen_timer = C.QTimer(self.dialog)
        self.listen_timer.timeout.connect(self.poll_listen)
        _HISTORY = self
        box = W.QVBoxLayout(self.dialog)
        box.setContentsMargins(22, 18, 22, 14)
        box.setSpacing(14)

        hero = W.QFrame()
        hero.setObjectName('hero')
        box.addWidget(hero)
        hero_row = W.QHBoxLayout(hero)
        hero_row.setContentsMargins(24, 18, 24, 18)
        hero_row.setSpacing(16)
        hero_text = W.QVBoxLayout()
        hero_text.setSpacing(4)
        _label(hero_text, '✦ 巴士乐友广场', 'heroTitle', False)
        _label(hero_text, '发现好歌 · 一键直达收听 · 周/月榜头衔', 'heroSub', False)
        hero_row.addLayout(hero_text)
        hero_row.addStretch()
        publish_btn = self.button(hero_row, '✦ 发布推歌', self.publish, True)
        publish_btn.setObjectName('heroPrimary')
        self.button(hero_row, '💬 发布帖子', self.publish_discussion)

        self.account_card = W.QFrame()
        self.account_card.setObjectName('profileStrip')
        box.addWidget(self.account_card)
        self.account = W.QHBoxLayout(self.account_card)
        self.account.setContentsMargins(14, 8, 14, 8)
        self.account.setSpacing(10)

        filters = _row(box)
        self.discussion_order = 'latest'
        self.tabs = []
        for index, title in enumerate(('最新推荐', '热门推歌', '💬 帖子频道', '🏆 周榜', '👑 月榜')):
            btn = self.button(filters, title, lambda i=index: self.feed(i))
            btn.setCheckable(True)
            btn.setObjectName('tab')
            self.tabs.append(btn)
        filters.addStretch()
        filters = _row(box)
        self.order_buttons = {}
        for order, caption in (('latest', '最新'), ('hot', '热门')):
            sort_btn = self.pill(filters, caption, lambda o=order: self._sort_discussion(o))
            sort_btn.setCheckable(True)
            self.order_buttons[order] = sort_btn
        self.search = _input(filters, '搜索歌曲 / 歌手 / 标签', 100)
        self.search.setObjectName('search')
        self.search.setMinimumWidth(160)
        self.search.returnPressed.connect(self.guard(self.feed))
        filters.setStretchFactor(self.search, 1)
        search_btn = self.button(filters, '搜索', self.feed)
        search_btn.setObjectName('pill')
        refresh_btn = self.button(filters, '↻', self.feed)
        refresh_btn.setObjectName('pill')
        refresh_btn.setToolTip('刷新广场')
        _label(filters, '收听', 'quiet', False)
        self.prefs_combo = W.QComboBox()
        self.prefs_combo.addItems(PLAYER_PREFS)
        self.prefs_combo.setObjectName('prefs')
        self.prefs_combo.setMinimumWidth(128)
        self.prefs_combo.setMaximumWidth(152)
        self.prefs_combo.setToolTip('点击「▶ 一键收听」时优先使用的播放器（默认跟随当前正在使用的播放器）')
        preferred = self.load_prefs()
        self.prefs_combo.setCurrentText(preferred)
        self.prefs_combo.currentTextChanged.connect(
            self.guard(lambda: self.save_prefs(self.prefs_combo.currentText())))
        filters.addWidget(self.prefs_combo)

        self.area, self.listing = _scroll(box)
        footer = _row(box)
        self.notice = _label(footer, '', 'notice')
        footer.addStretch()
        self.prev = self.button(footer, '上一页', lambda: self.feed(page=self.page - 1))
        self.counter = _label(footer, '', 'quiet', False)
        self.next = self.button(footer, '下一页', lambda: self.feed(page=self.page + 1))
        self.playback = _PlaylistDock(self, box)
        self.page = 1
        self.account_bar()
        if self.token:
            self.call('/me', self.restored, key='profile', failed=self.feed)
        else:
            self.feed()

    def apply_theme(self):
        if self.closed:
            return
        self.palette = _host_palette(self.host)
        self._qss = build_style(self.palette)
        try:
            self.dialog._dwm_palette = self.palette
            self.dialog.setStyleSheet(self._qss)
            _enable_dark_titlebar(self.dialog, self.palette)
            for child in self.dialog.findChildren(W.QDialog):
                child._dwm_palette = self.palette
                child.setStyleSheet(self._qss)
                _enable_dark_titlebar(child, self.palette)
        except RuntimeError:
            pass

    def load_prefs(self):
        try:
            obj = json.loads(self.prefs_path.read_text(encoding='utf-8'))
            player = obj.get('player') if isinstance(obj, dict) else ''
        except (OSError, ValueError, TypeError):
            player = ''
        if player == '自动匹配':
            return '跟随当前播放器'
        return player if player in PLAYER_PREFS else '跟随当前播放器'

    def save_prefs(self, player):
        if player == '自动匹配' or player not in PLAYER_PREFS:
            player = '跟随当前播放器'
        try:
            self.prefs_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self.prefs_path.parent))
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as out:
                    json.dump({'player': player}, out, ensure_ascii=False)
                os.replace(tmp, self.prefs_path)
            finally:
                Path(tmp).unlink(missing_ok=True)
        except OSError:
            self.notice.setText('收听偏好未能保存，本次仍会生效。')

    def restored(self, profile):
        self.account_bar(profile)
        self.feed()

    def shutdown(self, *_):
        global _window, _HISTORY
        self.closed = True
        self.playback.close()
        self.timer.stop()
        self.avatar_timer.stop()
        self.listen_timer.stop()
        self.avatar_pool.shutdown(wait=False, cancel_futures=True)
        self.avatar_pending.clear()
        self.avatar_cache.clear()
        self.cover_pending.clear()
        self.cover_cache.clear()
        self.pending.clear()
        self._comment_drawers.clear()
        self._open_comments.clear()
        self.listen_inflight = 0
        while True:
            try:
                self.listen_results.get_nowait()
            except queue.Empty:
                break
        self.token = ''
        if _window is self:
            _window = None
        if _HISTORY is self:
            _HISTORY = None

    def guard(self, fn):
        def guarded(*_):
            try:
                fn()
            except Exception:
                self.notice.setText('操作未完成，请刷新后再试。')
        return guarded

    def button(self, box, title, fn, primary=False):
        btn = W.QPushButton(title)
        if primary:
            btn.setObjectName('primary')
        btn.setCursor(C.Qt.PointingHandCursor)
        btn.clicked.connect(self.guard(fn))
        box.addWidget(btn)
        return btn

    def pill(self, box, title, fn):
        btn = self.button(box, title, fn)
        btn.setObjectName('pill')
        return btn

    def popup(self, title, width=440, height=285, parent=None):
        dlg = _DarkDialog(parent or self.dialog, palette=self.palette)
        dlg._dwm_palette = self.palette
        dlg.setAttribute(C.Qt.WA_DeleteOnClose)
        dlg.setWindowFlags(C.Qt.Dialog | C.Qt.WindowTitleHint | C.Qt.WindowCloseButtonHint)
        dlg.setWindowModality(C.Qt.WindowModal)
        dlg.setWindowTitle(title)
        dlg.setStyleSheet(self._qss)
        dlg.resize(width, height)
        outer = W.QVBoxLayout(dlg)
        outer.setContentsMargins(18, 16, 18, 16)
        _label(outer, title, 'song')
        box = W.QVBoxLayout()
        outer.addLayout(box, 1)
        dlg.notice = _label(outer, '', 'notice')
        dlg.show()
        _enable_dark_titlebar(dlg, self.palette)
        return dlg, box

    def call(self, path, success, data=None, *, method=None, key=None, dlg=None, failed=None, notice=None):
        if self.closed:
            return
        method = method or ('GET' if data is None else 'POST')
        key = key or (method, path)
        if key in self.pending and method != 'GET':
            return
        target = dlg or self.dialog
        target_notice = notice if notice is not None else (dlg.notice if dlg else self.notice)
        if len(self.inflight) >= 10:
            try:
                target_notice.setText('还有请求正在处理，请稍候。')
                if target_notice is not self.notice and dlg is None:
                    target_notice.setVisible(True)
            except RuntimeError:
                pass
            if failed and method == 'POST' and path.endswith('/like'):
                failed()
            return
        self.serial += 1
        serial = self.serial
        thread = threading.Thread(target=_request, daemon=True,
                                  args=(self.results, serial, self.host['api_base'], method, path, data, self.token))
        thread.start()
        self.inflight.add(serial)
        self.pending[key] = (serial, target, target_notice, success, failed)
        if method != 'GET':
            try:
                target_notice.setText('正在提交…')
                if target_notice is not self.notice and dlg is None:
                    target_notice.setVisible(True)
            except RuntimeError:
                pass
        if not self.timer.isActive():
            self.timer.start(75)

    def poll(self):
        while True:
            try:
                serial, status, data, error = self.results.get_nowait()
            except queue.Empty:
                break
            self.inflight.discard(serial)
            key = next((k for k, item in self.pending.items() if item[0] == serial), None)
            if key is None:
                continue
            _, target, notice, success, failed = self.pending.pop(key)
            try:
                if status == 401 and self.token:
                    self.signed_out()
                    self.notice.setText('登录已过期，请重新登录。')
                    continue
                if target is not self.dialog and not target.isVisible():
                    continue
                notice.setText(error)
                if target is self.dialog and notice is not self.notice:
                    notice.setVisible(bool(error))
                if error:
                    if failed:
                        failed()
                else:
                    success(data)
            except RuntimeError:
                # A child dialog or a refreshed post may already have been deleted.
                continue
            except Exception:
                self.notice.setText('暂时无法显示返回内容，请刷新重试。')
        if not self.inflight:
            self.timer.stop()

    def avatar(self, row, user, side=44):
        label = W.QLabel()
        label.setFixedSize(side, side)
        row.addWidget(label, 0, C.Qt.AlignVCenter)
        path = user.get('avatar_url') or ''
        valid = re.fullmatch(r'/app/api/community(/avatar/[1-9][0-9]{0,18}\?v=[0-9]{1,19})', path)
        path = valid[1] if valid else ''
        expiry, image = self.avatar_cache.get(path, (0, None))
        if path and expiry > time.monotonic():
            self.avatar_cache.move_to_end(path)
        elif path and not self.closed:
            image = None
            if path not in self.avatar_pending and len(self.avatar_pending) < 96:
                self.avatar_pending[path] = []
                self.avatar_pool.submit(_fetch_avatar, self.avatar_results, self.host['api_base'], path)
                if not self.avatar_timer.isActive():
                    self.avatar_timer.start(90)
            if path in self.avatar_pending:
                self.avatar_pending[path].append((label, user, side))
        label.setPixmap(_portrait(user, image, side=side, pal=self.palette))

    @staticmethod
    def _cover_path(raw, base):
        if not isinstance(raw, str):
            return ''
        raw = raw.strip()
        if not raw:
            return ''
        if raw.startswith('http://') or raw.startswith('https://'):
            parts = urlsplit(raw)
            base_parts = urlsplit(str(base))
            if parts.scheme != 'https' or parts.netloc.lower() != base_parts.netloc.lower():
                return ''
            raw = parts.path + ('?' + parts.query if parts.query else '')
        if not raw.startswith('/'):
            return ''
        if not raw.startswith('/app/api/community/'):
            raw = '/app/api/community' + raw
        pattern = (r'^/app/api/community/[A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_\-]+)*'
                   r'(?:/[A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_\-]+)*){0,6}'
                   r'(?:\?[A-Za-z0-9_.=&%-]{1,80})?$')
        return raw if re.fullmatch(pattern, raw) else ''

    def cover(self, row, post, side=64):
        holder = W.QLabel()
        holder.setFixedSize(side, side)
        holder.setAlignment(C.Qt.AlignCenter)
        row.addWidget(holder)
        raw = post.get('cover_url') or ''
        path = self._cover_path(raw, self.host['api_base'])
        self._request_cover(path, holder, side)
        return holder

    def discussion_image(self, box, post):
        path = self._cover_path(post.get('image_url') or post.get('cover_url'), self.host['api_base'])
        if not path:
            return
        view = self

        class Photo(W.QLabel):
            pic = None

            def display(self, raw):
                if not raw:
                    self.setText('配图暂时无法加载')
                    return
                self.pic = _square(raw, 640, fit=True)
                self.raw = raw
                self.setCursor(C.Qt.PointingHandCursor)
                self.fit_width()

            def fit_width(self):
                if self.pic is not None:
                    pic = self.pic.scaled(min(self.pic.width(), max(1, self.width())), 300,
                                          C.Qt.KeepAspectRatio, C.Qt.SmoothTransformation)
                    self.setFixedHeight(pic.height())
                    self.setPixmap(pic)

            def resizeEvent(self, event):
                super().resizeEvent(event)
                if event.oldSize().width() != event.size().width():
                    self.fit_width()

            def mouseReleaseEvent(self, event):
                if self.pic is not None and event.button() == C.Qt.LeftButton:
                    _, outer = view.popup('查看配图', 760, 620)
                    _, inner = _scroll(outer)
                    _label(inner, '').setPixmap(_square(self.raw, 960, fit=True))

        photo = Photo('正在加载配图…')
        photo.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        photo.setToolTip('点击查看大图')
        box.addWidget(photo)
        self._request_cover(path, photo, 0)

    def _request_cover(self, path, holder, side):
        # Keep compressed bytes in the LRU for full-size discussion images.
        expiry, image = self.cover_cache.get(path, (0, None))
        if path and expiry > time.monotonic():
            self.cover_cache.move_to_end(path)
        elif path and not self.closed:
            image = None
            if path not in self.cover_pending and len(self.cover_pending) < 96:
                self.cover_pending[path] = []
                self.avatar_pool.submit(_fetch_cover, self.cover_results, self.host['api_base'], path)
                if not self.avatar_timer.isActive():
                    self.avatar_timer.start(90)
            if path in self.cover_pending:
                self.cover_pending[path].append((holder, side))
        if not side:
            if expiry > time.monotonic():
                holder.display(image)
        elif image is None:
            holder.setPixmap(_vinyl_icon(side, pal=self.palette))
        elif side == 64:
            holder.setPixmap(image)
        else:
            holder.setPixmap(image.scaled(side, side, C.Qt.KeepAspectRatio, C.Qt.SmoothTransformation))

    def poll_avatars(self):
        while True:
            try:
                path, raw = self.avatar_results.get_nowait()
            except queue.Empty:
                break
            try:
                image = _square(raw, 88)
            except Exception:
                image = None
            self.avatar_cache[path] = (time.monotonic() + (300 if image is not None else 20), image)
            if len(self.avatar_cache) > 96:
                self.avatar_cache.popitem(last=False)
            for label, user, side in self.avatar_pending.pop(path, []):
                try:
                    label.setPixmap(_portrait(user, image, side=side, pal=self.palette))
                except RuntimeError:
                    pass  # The user has already switched pages.
        while True:
            try:
                path, raw = self.cover_results.get_nowait()
            except queue.Empty:
                break
            pending = self.cover_pending.pop(path, [])
            try:
                image = (raw or None) if pending and not pending[0][1] else _rounded_pixmap(_square(raw, 64), 64, 10)
            except Exception:
                image = None
            self.cover_cache[path] = (time.monotonic() + (300 if image is not None else 20), image)
            if len(self.cover_cache) > 96:
                self.cover_cache.popitem(last=False)
            for label, side in pending:
                try:
                    if not side:
                        label.display(image)
                    elif image is None:
                        label.setPixmap(_vinyl_icon(side, pal=self.palette))
                    elif side == 64:
                        label.setPixmap(image)
                    else:
                        label.setPixmap(image.scaled(side, side, C.Qt.KeepAspectRatio, C.Qt.SmoothTransformation))
                except (RuntimeError, ValueError):
                    pass
        if not self.avatar_pending and not self.cover_pending:
            self.avatar_timer.stop()

    def poll_listen(self):
        while True:
            try:
                button, title, result = self.listen_results.get_nowait()
            except queue.Empty:
                break
            self.listen_inflight = max(0, self.listen_inflight - 1)
            if button is not None:
                try:
                    button.setText('▶ 一键收听')
                    button.setEnabled(True)
                except RuntimeError:
                    pass
            if self.closed:
                continue
            result = result if isinstance(result, dict) else {}
            if result.get('played'):
                player_name = result.get('player') or '播放器'
                self.notice.setText(result.get('msg') or ('已在 %s 播放《%s》' % (player_name, title)))
                continue
            url = str(result.get('url') or '')
            label = str(result.get('player') or '网易云音乐')
            opened, scheme = _open_listen_url(url)
            if opened:
                if scheme == 'https':
                    if result.get('explicit_web'):
                        self.notice.setText('已在浏览器打开%s查找《%s》' % (label, title))
                    else:
                        self.notice.setText('未检测到本地播放器，已在浏览器打开《%s》' % title)
                else:
                    self.notice.setText('已唤起%s播放《%s》' % (label, title))
            else:
                self.notice.setText('未能打开播放器或网页，请稍后再试。')
        if self.listen_inflight <= 0:
            self.listen_timer.stop()

    def _resolve_and_open_song(self, title, artist, post_platform, pref_player, button=None):
        if self.closed:
            return
        self.playback.close()
        if button is not None:
            try:
                button.setEnabled(False)
                button.setText('查找中…')
            except RuntimeError:
                button = None
        active_player = _detect_active_player(self.host) if pref_player in ('跟随当前播放器', '自动匹配') else ''
        host_ref = self.host
        self.listen_inflight += 1

        def worker():
            try:
                res = _resolve_listen_target(
                    title, artist, post_platform, pref_player,
                    host=host_ref, active_player=active_player)
            except Exception:
                res = {}
            self.listen_results.put((button, title, res))

        threading.Thread(target=worker, daemon=True, name='CommunityListen').start()
        if not self.listen_timer.isActive():
            self.listen_timer.start(75)

    def listen_button(self, post):
        btn = W.QPushButton('▶ 一键收听')
        btn.setObjectName('listen')
        btn.setMinimumWidth(110)
        btn.setFixedHeight(34)
        btn.setCursor(C.Qt.PointingHandCursor)

        def trigger():
            pref = self.prefs_combo.currentText() if getattr(self, 'prefs_combo', None) is not None else '跟随当前播放器'
            self._resolve_and_open_song(
                post.get('song_title') or post.get('title') or '',
                post.get('artist') or '', post.get('platform') or '', pref, button=btn)

        btn.clicked.connect(self.guard(trigger))
        return btn

    def change_avatar(self, reset=False):
        if 'avatar' in self.pending:
            return
        data = None
        if not reset:
            file, _ = W.QFileDialog.getOpenFileName(self.dialog, '更换头像', '', '图片 (*.jpg *.jpeg *.png *.webp)')
            if not file:
                return
            try:
                with open(file, 'rb') as src:
                    raw = src.read(16 * 1024 * 1024 + 1)
                if len(raw) > 16 * 1024 * 1024:
                    raise ValueError('请选择 16 MB 以内的图片。')
                pix = _square(raw, 128)
                out = C.QBuffer()
                out.open(C.QIODevice.WriteOnly)
                if not pix.save(out, 'PNG') or not 0 < out.size() <= 128 * 1024:
                    raise ValueError('无法压缩此图片，请换一张。')
                data = dict(image_b64=base64.b64encode(bytes(out.data())).decode('ascii'))
            except (OSError, ValueError) as exc:
                self.notice.setText(str(exc) if isinstance(exc, ValueError) else '无法读取图片。')
                return

        def saved(profile):
            self.account_bar(profile)
            self.feed(page=self.page)
        self.call('/me/avatar', saved, data, method='DELETE' if reset else 'POST', key='avatar')

    def title_menu(self, anchor, profile):
        menu = W.QMenu(self.dialog)
        current = (profile.get('current_title') or (profile.get('user') or {}).get('title') or {}).get('id')
        clear_action = menu.addAction('不佩戴头衔')
        clear_action.setCheckable(True)
        clear_action.setChecked(not current)
        clear_action.triggered.connect(self.guard(lambda: self.equip(None)))
        titles = profile.get('titles') or []
        if titles:
            menu.addSeparator()
        for title in titles:
            action = menu.addAction((title.get('icon') or '') + ' ' + str(title.get('name') or ''))
            action.setCheckable(True)
            action.setChecked(title.get('id') == current)
            action.triggered.connect(self.guard(lambda tid=title.get('id'): self.equip(tid)))
        menu.exec_(anchor.mapToGlobal(C.QPoint(0, anchor.height() + 4)))

    def account_bar(self, profile=None):
        self.profile = profile
        _clear(self.account)
        if profile:
            user = profile['user']
            self.avatar(self.account, user)
            name_box = W.QVBoxLayout()
            name_box.setSpacing(1)
            name_line = W.QHBoxLayout()
            name_line.setSpacing(6)
            name = _label(name_line, user['display_name'], 'author', False)
            name.setToolTip('@' + user.get('username', ''))
            if user.get('is_admin'):
                _label(name_line, '管理员', 'admin', False)
            name_box.addLayout(name_line)
            _label(name_box, '@' + str(user.get('username', '')), 'quiet', False)
            self.account.addLayout(name_box)
            _badge(self.account, profile.get('current_title') or user.get('title'))
            self.account.addStretch()
            title_btn = self.pill(self.account, '切换头衔', lambda: self.title_menu(title_btn, profile))
            self.pill(self.account, '更换头像', self.change_avatar)
            if user.get('avatar_url'):
                self.pill(self.account, '恢复默认', lambda: self.change_avatar(True))
            if self.token:
                self.pill(self.account, '登出', self.logout)
        else:
            if self.token:
                self.account.addStretch()
                self.pill(self.account, '读取账号', lambda: self.call('/me', self.restored, key='profile'))
                self.pill(self.account, '登出', self.logout)
            else:
                _label(self.account, '登录后可发布推歌、点赞评论并解锁周/月榜专属头衔', 'quiet', False)
                self.account.addStretch()
                self.pill(self.account, '登录', self.login)
                self.pill(self.account, '注册', lambda: self.login(True))

    def equip(self, tid):
        def changed(data):
            self.account_bar(data)
            self.feed(page=self.page)
        self.call('/me/title', changed, {'title_id': tid}, failed=lambda: self.account_bar(self.profile))

    def signed_out(self):
        self.pending.clear()
        self.playback.close()
        self.token = ''
        for child in self.dialog.findChildren(W.QDialog):
            child.close()
        self.account_bar()
        self.feed()
        try:
            _session(self.path, '')
        except OSError:
            self.notice.setText('请检查本机登录文件的删除权限。')

    def logout(self):
        def offline():
            self.signed_out()
            self.notice.setText('已清除本机登录状态，服务器暂未确认登出。')
        self.call('/auth/logout', lambda _: self.signed_out(), {}, failed=offline)

    def member(self):
        if self.profile:
            return True
        if self.token:
            self.call('/me', self.restored, key='profile')
            self.notice.setText('正在读取账号，请稍后重试。')
        else:
            self.login()
        return False

    def login(self, register=False):
        dlg, box = self.popup('注册乐友账号' if register else '登录乐友广场')
        username = _input(box, '用户名 · 2～20 个中文、字母、数字、_ 或 -', 20)
        if register:
            nickname = _input(box, '昵称（选填）', 24)
        password = _input(box, '密码 · 8～64 位，包含字母和数字', 64)
        password.setEchoMode(W.QLineEdit.Password)
        if register:
            line = _row(box)
            code = _input(line, '输入图中字符', 4)
            image = self.button(line, '获取验证码', lambda: renew())
            image.setToolTip('点击更换验证码')
            image.setIconSize(C.QSize(164, 56))

            def render(data):
                image.setIcon(G.QIcon(_captcha(data['svg'], pal=self.palette)))
                image.setText('')
                dlg.captcha_id = data['captcha_id']

            def renew():
                dlg.captcha_id = ''
                code.clear()
                image.setIcon(G.QIcon())
                image.setText('点击刷新验证码')
                self.call('/captcha', render, key='captcha', dlg=dlg)
            renew()

        def logged(data):
            self.pending.clear()
            self.token = data.pop('token')
            dlg.accept()
            self.account_bar(data)
            self.feed()
            try:
                _session(self.path, self.token)
            except Exception:
                self.notice.setText('已登录，未能安全保存凭据，关闭后需重新登录。')

        def submit():
            if not username.text().strip() or not password.text():
                dlg.notice.setText('请填写用户名和密码。')
                return
            data = dict(username=username.text().strip(), password=password.text())
            if register:
                if not dlg.captcha_id or not code.text().strip():
                    dlg.notice.setText('请先输入图中的验证码。')
                    return
                if nickname.text().strip():
                    data['display_name'] = nickname.text().strip()
                data.update(captcha_id=dlg.captcha_id, captcha_code=code.text().strip())
            self.call('/auth/register' if register else '/auth/login', logged, data, dlg=dlg,
                      failed=renew if register else None)
        self.button(box, '注册并登录' if register else '登录', submit, True)
        (code if register else password).returnPressed.connect(self.guard(submit))
        username.setFocus()

    def _sort_discussion(self, order):
        self.discussion_order = order
        self.feed(2)

    def feed(self, tab=None, page=1):
        if self.closed:
            return
        if tab is not None:
            if (self.tab == 2) != (tab == 2):
                self.search.clear()
            self.tab = tab
        discussion = self.tab == 2
        for order, button in self.order_buttons.items():
            button.setVisible(discussion)
            button.setChecked(order == self.discussion_order)
        self.search.setPlaceholderText('搜索标题 / 正文 / 标签' if discussion else '搜索歌曲 / 歌手 / 标签')
        self.page = max(1, page)
        for i, button in enumerate(self.tabs):
            button.setChecked(i == self.tab)
        self.prev.setEnabled(False)
        self.next.setEnabled(False)
        self.counter.setText('')
        self.notice.setText('正在读取帖子…' if discussion else '正在读取推荐…')
        query = self.search.text().strip()
        board = self.tab >= 3
        if board:
            path = '/leaderboard?period=' + ('week' if self.tab == 3 else 'month')
        elif discussion:
            path = '/posts?' + urlencode(dict(post_type='discussion', tab=self.discussion_order,
                                              page=self.page, limit=20, q=query))
        else:
            path = '/posts?' + urlencode(dict(tab='hot' if self.tab else 'latest', page=self.page,
                                              limit=20, q=query))

        def loaded(data):
            self._comment_drawers.clear()
            self._open_comments.clear()
            _clear(self.listing)
            self.area.verticalScrollBar().setValue(0)
            if board:
                self.rankings(data)
                posts = data['top_posts']
            else:
                posts = data['posts']
            shown = 0
            for rank, post in enumerate(posts, 1):
                if board and query:
                    fields = [post[k] for k in ('song_title', 'artist', 'album', 'comment', 'lyric_quote')]
                    if query.casefold() not in ' '.join(fields + post['tags']).casefold():
                        continue
                self.post(post, rank if board else None, data.get('playlist') if board else None)
                shown += 1
            if not shown and discussion:
                _label(self.listing, '没有匹配的帖子。' if query else '还没有帖子，来聊聊吧。', 'quiet')
            elif not shown:
                _label(self.listing, '没有找到匹配的歌曲，换个关键词试试。' if query else
                       '这里还没有推荐，欢迎分享你喜欢的第一首歌。', 'quiet')
            self.prev.setEnabled(not board and self.page > 1)
            self.next.setEnabled(bool(data.get('has_more')))
            self.counter.setText('第 %d 页' % self.page if not board else '榜内搜索 · Top 20')
            self.notice.setText(('共显示 %d 篇帖子' if discussion else '共显示 %d 首推荐') % shown)

        def retry():
            self.prev.setEnabled(not board and self.page > 1)
        self._comment_drawers.clear()
        self._open_comments.clear()
        _clear(self.listing)
        self.call(path, loaded, key='feed', failed=retry)

    def rankings(self, data):
        period = '本周' if self.tab == 3 else '本月'
        playlist = data.get('playlist') or {}
        if playlist.get('tracks'):
            self.playback.card(playlist)
        box = _card(self.listing)
        _label(box, period + '推荐者荣耀榜 · Top 10', 'song')
        for item in data['top_recommenders']:
            _author(self, box, item['author'], '%02d   ' % item['rank'])
            best = item['best_post']
            row = _row(box)
            self.cover(row, best, 40)
            _label(row, '♥ %d  ·  最佳推荐  %s  %s' %
                   (item['like_count'], best.get('song_title', ''), best.get('artist', '')), 'quiet', False)
            row.addStretch()
            row.addWidget(self.listen_button(best))
            if playlist.get('tracks'):
                self.pill(row, '▶ 连播', lambda p=best: self.playback.start(playlist, p))
        if not data['top_recommenders']:
            _label(box, '榜单等待第一份喜欢。', 'quiet')
        _label(box, '上期获奖头衔', 'song')
        for winner in data['last_winners']:
            _author(self, box, winner['author'], '%02d   ' % winner['rank'], winner['title'])
        if not data['last_winners']:
            _label(box, '上期暂无获奖记录。', 'quiet')
        _label(box, '每周一、每月 1 日 00:00（北京时间）结算，前三名获得专属头衔。', 'quiet')
        _label(self.listing, period + '最受欢迎推歌 · Top 20', 'song')

    def can_delete(self, author):
        user = self.profile['user'] if self.profile else {}
        return user.get('is_admin') or user.get('id') == author['id']

    def _song_body(self, inner, post, playlist):
        track = W.QFrame()
        track.setObjectName('track')
        inner.addWidget(track)
        bar = W.QHBoxLayout(track)
        bar.setContentsMargins(12, 10, 12, 10)
        bar.setSpacing(12)
        self.cover(bar, post, 64)
        info = W.QVBoxLayout()
        info.setSpacing(4)
        title_line = W.QHBoxLayout()
        title_line.setSpacing(8)
        _label(title_line, post['song_title'], 'song', True)
        _label(title_line, post.get('platform') or '其他', 'platform', False)
        title_line.addStretch()
        info.addLayout(title_line)
        meta = ' · '.join(part for part in (post.get('artist'), post.get('album')) if part)
        if meta:
            _label(info, meta, 'quiet', True)
        tags = post.get('tags') or []
        if tags:
            tags_line = W.QHBoxLayout()
            tags_line.setSpacing(6)
            for index, tag in enumerate(tags):
                _tag_chip(tags_line, tag, index, pal=self.palette)
            tags_line.addStretch()
            info.addLayout(tags_line)
        info.addStretch()
        bar.addLayout(info, 1)
        listen = self.listen_button(post)
        bar.addWidget(listen, 0, C.Qt.AlignVCenter)

        if playlist and playlist.get('tracks'):
            self.pill(bar, '▶ 连播', lambda: self.playback.start(playlist, post))
        if post.get('lyric_quote'):
            _label(inner, '“ ' + post['lyric_quote'] + ' ”', 'quote')
        if post.get('comment'):
            _label(inner, post['comment'])

    def post(self, post, rank, playlist=None):
        pid = post['id']
        inner = _card(self.listing)
        author = post['author']
        head = _row(inner)
        if rank:
            _label(head, '%02d' % rank, 'tag', False)
        if post.get('pinned'):
            _label(head, '置顶', 'tag', False)
        self.avatar(head, author)
        name_box = W.QVBoxLayout()
        name_box.setSpacing(1)
        name_line = W.QHBoxLayout()
        name_line.setSpacing(6)
        name = _label(name_line, author['display_name'], 'author', False)
        name.setToolTip('@' + str(author.get('username', '')))
        if author.get('is_admin'):
            _label(name_line, '管理员', 'admin', False)
        name_box.addLayout(name_line)
        _label(name_box, time.strftime('%Y-%m-%d %H:%M', time.localtime(post.get('created_at', 0))),
               'quiet', False)
        head.addLayout(name_box)
        _badge(head, author.get('title'))
        head.addStretch()
        client = {'web': '网页', 'pc': 'PC 插件', 'android': 'Android 插件'}.get(post.get('source_client'), '其他')
        _label(head, client, 'client', False)

        if post.get('post_type') == 'discussion':
            _label(inner, post.get('title') or post.get('song_title', ''), 'song')
            _label(inner, post.get('content') or post.get('comment', ''))
            self.discussion_image(inner, post)
            if post.get('tags'):
                tags = _row(inner)
                for index, tag in enumerate(post['tags']):
                    _tag_chip(tags, tag, index, pal=self.palette)
                tags.addStretch()
        else:
            self._song_body(inner, post, playlist)

        divider = W.QFrame()
        divider.setObjectName('divider')
        inner.addWidget(divider)
        actions = W.QHBoxLayout()
        actions.setContentsMargins(0, 2, 0, 0)
        actions.setSpacing(8)
        actions.addStretch()
        inner.addLayout(actions)

        def liked(data):
            like.setChecked(bool(data['liked']))
            like.setText(('♥ ' if data['liked'] else '♡ ') + str(data['like_count']))
            like.setEnabled(True)

        def toggle():
            liked(post)
            if not self.member():
                return
            if self.profile['user']['id'] == post['author']['id']:
                self.notice.setText('这是你自己的帖子，可以给其他乐友的分享点赞。')
                return
            like.setEnabled(False)

            def update(data):
                post.update(liked=data['liked'], like_count=data['like_count'])
                liked(post)
            self.call('/posts/%d/like' % pid, update, {}, failed=lambda: liked(post))
        like = self.button(actions, '', toggle)
        like.setObjectName('action')
        like.setCheckable(True)
        liked(post)

        # Inline expandable comments drawer (replaces legacy modal popup)
        drawer = W.QFrame()
        drawer.setObjectName('inlineComments')
        drawer.setVisible(False)
        drawer_box = W.QVBoxLayout(drawer)
        drawer_box.setContentsMargins(12, 12, 12, 12)
        drawer_box.setSpacing(8)

        state = {
            'loaded': False,
            'loading': False,
            'page': 0,
            'has_more': False,
            'total': None,
            'items': [],
            'drawer': drawer,
        }

        comment_btn = self.button(actions, '评论 %d' % max(0, int(post.get('comment_count') or 0)),
                                  lambda: toggle_comments())
        comment_btn.setObjectName('action')
        comment_btn.setProperty('active', False)

        report_btn = self.button(actions, '举报', lambda: self.report('post', pid))
        report_btn.setObjectName('action')
        if self.can_delete(post['author']):
            delete_btn = self.button(actions, '删除', lambda: self.remove('posts', pid, self.dialog,
                                                                    lambda: self.feed(page=self.page)))
            delete_btn.setObjectName('action')

        inner.addWidget(drawer)

        status_label = _label(drawer_box, '', 'notice', True)
        status_label.setVisible(False)

        def set_status(text):
            try:
                status_label.setText(str(text or ''))
                status_label.setVisible(bool(text))
            except RuntimeError:
                pass

        def sync_comment_btn():
            try:
                count = max(0, int(post.get('comment_count') or 0))
                opened = drawer.isVisible()
                comment_btn.setText(('收起评论 %d' if opened else '评论 %d') % count)
                comment_btn.setProperty('active', opened)
                st = comment_btn.style()
                if st is not None:
                    st.unpolish(comment_btn)
                    st.polish(comment_btn)
            except RuntimeError:
                pass

        # 1) Top inline compose row
        compose_holder = W.QHBoxLayout()
        compose_holder.setSpacing(8)
        drawer_box.insertLayout(0, compose_holder)
        content_input = None
        send_btn = None

        if self.profile:
            content_input = _input(compose_holder, '写下你的想法 · 2 ~ 400 字', 400)
            send_btn = self.button(compose_holder, '发表评论', lambda: submit_comment(), True)
            content_input.returnPressed.connect(self.guard(lambda: submit_comment()))
        else:
            _label(compose_holder, '登录后即可发表评论', 'quiet', False)
            compose_holder.addStretch()
            self.pill(compose_holder, '登录后参与评论', self.member)

        # 3) Comment list container (hairline-separated rows, no heavy nested cards)
        list_box = W.QVBoxLayout()
        list_box.setContentsMargins(0, 2, 0, 0)
        list_box.setSpacing(0)
        drawer_box.addLayout(list_box)

        # 4) Bottom "load more" button
        more_row = W.QHBoxLayout()
        more_row.setContentsMargins(0, 4, 0, 0)
        more_row.addStretch()
        more_btn = self.pill(more_row, '加载更多评论', lambda: load_comments(state['page'] + 1, append=True))
        more_btn.setVisible(False)
        more_row.addStretch()
        drawer_box.addLayout(more_row)

        def sync_more_btn():
            try:
                total = state['total']
                if isinstance(total, int) and total >= 0:
                    show = len(state['items']) < total
                else:
                    show = bool(state['has_more'])
                more_btn.setVisible(show)
                more_btn.setEnabled(not state['loading'])
                more_btn.setText('加载中…' if state['loading'] and state['loaded'] else '加载更多评论')
            except RuntimeError:
                pass

        def add_comment_row(entry, index):
            row_frame = W.QFrame()
            row_frame.setObjectName('commentRowFirst' if index == 0 else 'commentRow')
            row_layout = W.QVBoxLayout(row_frame)
            row_layout.setContentsMargins(0, 7, 0, 7)
            row_layout.setSpacing(4)

            hdr = W.QHBoxLayout()
            hdr.setSpacing(6)
            entry_author = entry.get('author') or {}
            self.avatar(hdr, entry_author, side=24)
            author_lbl = _label(hdr, entry_author.get('display_name') or '乐友', 'commentAuthor', False)
            if entry_author.get('username'):
                author_lbl.setToolTip('@' + str(entry_author.get('username', '')))
            if entry_author.get('is_admin'):
                _label(hdr, '管理员', 'admin', False)
            _badge(hdr, entry_author.get('title'), compact=True)
            ts_text = _short_time(entry.get('created_at', 0))
            if ts_text:
                _label(hdr, ts_text, 'faint', False)
            hdr.addStretch()
            cid = entry.get('id')
            if self.profile and cid is not None:
                rep_btn = self.button(hdr, '举报', lambda c=cid: self.report('comment', c))
                rep_btn.setObjectName('commentAction')
            if cid is not None and self.can_delete(entry_author):
                del_btn = self.button(
                    hdr, '删除',
                    lambda c=cid: self.remove('comments', c, self.dialog, lambda c_id=c: on_deleted(c_id)))
                del_btn.setObjectName('commentAction')
            row_layout.addLayout(hdr)

            body_row = W.QHBoxLayout()
            body_row.setContentsMargins(30, 0, 0, 0)
            body_row.setSpacing(0)
            _label(body_row, entry.get('content') or '', 'commentBody', True)
            row_layout.addLayout(body_row)
            list_box.addWidget(row_frame)

        def _relayout_drawer():
            try:
                drawer.updateGeometry()
                host_widget = self.area.widget()
                if host_widget is not None:
                    host_widget.updateGeometry()
                    host_widget.adjustSize()
            except RuntimeError:
                pass

        def render_all():
            try:
                _clear(list_box)
                if not state['items']:
                    _label(list_box, '暂时还没有评论，来抢沙发吧。', 'quiet', True)
                else:
                    for idx, entry in enumerate(state['items']):
                        add_comment_row(entry, idx)
                sync_more_btn()
                _relayout_drawer()
            except RuntimeError:
                pass

        def on_deleted(cid):
            state['items'] = [item for item in state['items'] if item.get('id') != cid]
            post['comment_count'] = max(0, int(post.get('comment_count') or 0) - 1)
            if isinstance(state['total'], int):
                state['total'] = max(0, state['total'] - 1)
            sync_comment_btn()
            render_all()
            if not state['items'] and state['has_more']:
                load_comments(1, append=False)

        def load_comments(page, append=False):
            if state['loading']:
                return
            state['loading'] = True
            if not append:
                set_status('正在加载评论…')
            sync_more_btn()
            path = '/posts/%d/comments?page=%d&limit=20' % (pid, max(1, page))

            def loaded(data):
                state['loading'] = False
                state['loaded'] = True
                state['page'] = max(1, page)
                state['has_more'] = bool(data.get('has_more'))
                if isinstance(data.get('total'), int):
                    state['total'] = data['total']
                    post['comment_count'] = data['total']
                incoming = list(data.get('comments') or [])
                set_status('')
                if append:
                    existing_ids = {item.get('id') for item in state['items'] if item.get('id') is not None}
                    added_any = False
                    if not state['items'] and incoming:
                        _clear(list_box)
                    for entry in incoming:
                        eid = entry.get('id')
                        if eid is not None and eid in existing_ids:
                            continue
                        idx = len(state['items'])
                        state['items'].append(entry)
                        if eid is not None:
                            existing_ids.add(eid)
                        try:
                            add_comment_row(entry, idx)
                        except RuntimeError:
                            return
                        added_any = True
                    if not added_any and not state['items']:
                        render_all()
                else:
                    state['items'] = incoming
                    render_all()
                sync_comment_btn()
                sync_more_btn()

            def on_fail():
                state['loading'] = False
                sync_more_btn()

            self.call(path, loaded, key=('comments', pid), failed=on_fail, notice=status_label)

        def submit_comment():
            if not self.profile or content_input is None:
                self.member()
                return
            text = content_input.text().strip()
            if not 2 <= len(text) <= 400:
                set_status('评论长度需在 2 ~ 400 字之间。')
                return
            if send_btn is not None:
                try:
                    send_btn.setEnabled(False)
                except RuntimeError:
                    return
            set_status('正在发表评论…')

            def added(data):
                try:
                    content_input.clear()
                    if send_btn is not None:
                        send_btn.setEnabled(True)
                except RuntimeError:
                    return
                set_status('')
                post['comment_count'] = max(0, int(post.get('comment_count') or 0)) + 1
                if isinstance(state['total'], int):
                    state['total'] += 1
                sync_comment_btn()
                returned = data.get('comment') if isinstance(data, dict) else None
                if not state['has_more'] and isinstance(returned, dict) and isinstance(returned.get('author'), dict):
                    if not state['items']:
                        try:
                            _clear(list_box)
                        except RuntimeError:
                            return
                    idx = len(state['items'])
                    state['items'].append(returned)
                    try:
                        add_comment_row(returned, idx)
                    except RuntimeError:
                        return
                    sync_more_btn()
                elif not state['has_more'] and isinstance(data, dict) and data.get('id') is not None:
                    entry = {
                        'id': data['id'],
                        'author': dict(self.profile['user']),
                        'content': text,
                        'created_at': time.time(),
                    }
                    if not state['items']:
                        try:
                            _clear(list_box)
                        except RuntimeError:
                            return
                    idx = len(state['items'])
                    state['items'].append(entry)
                    try:
                        add_comment_row(entry, idx)
                    except RuntimeError:
                        return
                    sync_more_btn()
                else:
                    load_comments(max(1, state['page'] or 1), append=False)

            def failed():
                try:
                    if send_btn is not None:
                        send_btn.setEnabled(True)
                except RuntimeError:
                    pass

            self.call('/posts/%d/comments' % pid, added, {'content': text},
                      key=('comment_post', pid), failed=failed, notice=status_label)

        def toggle_comments():
            try:
                will_open = not drawer.isVisible()
                drawer.setVisible(will_open)
            except RuntimeError:
                return
            if will_open:
                self._open_comments.add(pid)
                if not state['loaded'] and not state['loading']:
                    load_comments(1, append=False)
            else:
                self._open_comments.discard(pid)
            sync_comment_btn()
            _relayout_drawer()

        state['toggle'] = toggle_comments
        self._comment_drawers[pid] = state

    def remove(self, kind, ident, parent, refresh):
        dlg, box = self.popup('确认删除', 340, 170, parent)
        _label(box, '删除后无法恢复，确定继续吗？')

        def done(_):
            dlg.accept()
            refresh()
        self.button(box, '确认删除', lambda: self.call('/%s/%d' % (kind, ident), done,
                                                       method='DELETE', dlg=dlg), True)

    def comments(self, post):
        """Toggle inline comments drawer for a post (no modal popup window)."""
        pid = post.get('id') if isinstance(post, dict) else post
        entry = self._comment_drawers.get(pid)
        if entry and callable(entry.get('toggle')):
            entry['toggle']()

    def report(self, kind, ident, parent=None):
        if not self.member():
            return
        dlg, box = self.popup('举报' + ('推歌' if kind == 'post' else '评论'), parent=parent)
        reason = W.QPlainTextEdit()
        reason.setPlaceholderText('请简要说明举报原因（2～200 字）')
        box.addWidget(reason)

        def sent(_):
            dlg.accept()
            (parent.notice if parent else self.notice).setText('已提交举报，谢谢你的帮助。')
        self.button(box, '提交举报', lambda: self.call('/reports', sent, dict(
            target_type=kind, target_id=ident, reason=reason.toPlainText().strip()), dlg=dlg), True)

    def _tag_editor(self, dlg, box, presets):
        selected_tags = []
        custom_tags = []
        preset_buttons = {}
        tag_count = _label(box, '标签 0 / 3', 'quiet', False)
        tag_grid = W.QGridLayout()
        tag_grid.setSpacing(6)
        columns = 3 if len(presets) == 6 else 4
        for index, name in enumerate(presets):
            btn = W.QPushButton('#' + name)
            btn.setObjectName('tagToggle')
            btn.setCheckable(True)
            btn.setCursor(C.Qt.PointingHandCursor)
            btn.clicked.connect(self.guard(lambda checked=False, n=name: toggle_preset(n)))
            tag_grid.addWidget(btn, index // columns, index % columns)
            preset_buttons[name] = btn
        box.addLayout(tag_grid)
        custom_row = _row(box)
        tag_input = _input(custom_row, '自定义标签，按回车添加', 16)
        tag_input.returnPressed.connect(self.guard(lambda: add_custom()))
        self.button(custom_row, '+ 添加', lambda: add_custom())
        chips_row = _row(box)

        def refresh_tags():
            for name, button in preset_buttons.items():
                button.setChecked(name in selected_tags)
            tag_count.setText('标签 %d / 3' % len(selected_tags))
            _clear(chips_row)
            for name in list(custom_tags):
                if name not in selected_tags:
                    custom_tags.remove(name)
                    continue
                chip = W.QPushButton('#' + name + '  ×')
                chip.setObjectName('tagChip')
                chip.setCursor(C.Qt.PointingHandCursor)
                chip.clicked.connect(self.guard(lambda checked=False, n=name: remove_tag(n)))
                chips_row.addWidget(chip)
            chips_row.addStretch()

        def remove_tag(name):
            if name in selected_tags:
                selected_tags.remove(name)
            if name in custom_tags:
                custom_tags.remove(name)
            refresh_tags()

        def toggle_preset(name):
            if name in selected_tags:
                selected_tags.remove(name)
                refresh_tags()
                return
            if len(selected_tags) >= 3:
                button = preset_buttons.get(name)
                if button is not None:
                    button.setChecked(False)
                dlg.notice.setText('最多添加 3 个标签，请先移除一个标签。')
                return
            selected_tags.append(name)
            refresh_tags()

        def add_custom():
            value = tag_input.text().strip().lstrip('#＃').strip()
            if not value:
                dlg.notice.setText('请输入标签名称。')
                return
            if len(value) > 16:
                dlg.notice.setText('单个标签请控制在 16 字以内。')
                return
            if value.casefold() in {t.casefold() for t in selected_tags}:
                tag_input.clear()
                dlg.notice.setText('标签 #%s 已经添加过了。' % value)
                return
            if len(selected_tags) >= 3:
                dlg.notice.setText('最多添加 3 个标签，请先移除一个标签。')
                return
            selected_tags.append(value)
            if value not in presets:
                custom_tags.append(value)
            tag_input.clear()
            refresh_tags()
            dlg.notice.setText('已添加标签 #%s' % value)

        refresh_tags()
        return selected_tags

    def publish_discussion(self):
        if not self.member():
            return
        dlg, outer = self.popup('发布帖子', 540, 580)
        _, box = _scroll(outer)
        title = _input(box, '帖子标题（2～80 字）', 80)
        body = W.QPlainTextEdit()
        body.setPlaceholderText('想和乐友分享什么？（4～2000 字）')
        body.setMinimumHeight(140)
        box.addWidget(body)
        tags = self._tag_editor(dlg, box, ('日常聊天', '歌单交流', '提词器美化', '老机点亮', '求歌寻曲', '功能建议'))
        image_b64 = ''
        row = _row(box)
        preview = _label(row, '可选一张配图', 'quiet')

        def choose():
            nonlocal image_b64
            path, _ = W.QFileDialog.getOpenFileName(dlg, '选择配图', '', '图片 (*.jpg *.jpeg *.png *.webp)')
            if not path:
                return
            try:
                pic = _square(_read_cover_file(path), 960, fit=True)
                data = _encode_cover(pic, 210 * 1024)  # 280 KiB including base64 expansion
            except (ValueError, OSError):
                dlg.notice.setText('配图无法读取或过大，请换一张图片。')
                return
            image_b64 = base64.b64encode(data).decode('ascii')
            preview.setPixmap(pic.scaled(160, 88, C.Qt.KeepAspectRatio, C.Qt.SmoothTransformation))
            dlg.notice.setText('')

        def remove():
            nonlocal image_b64
            image_b64 = ''
            preview.setText('可选一张配图')

        def published(_):
            dlg.accept()
            self.search.clear()
            self.discussion_order = 'latest'
            self.feed(2)

        def submit():
            name, content = title.text().strip(), body.toPlainText().strip()
            if not 2 <= len(name) <= 80 or not 4 <= len(content) <= 2000:
                dlg.notice.setText('请输入 2～80 字的标题和 4～2000 字的正文。')
                return
            self.call('/posts', published, dict(post_type='discussion', title=name, content=content,
                                                tags=list(tags), image_b64=image_b64, source_client='pc'), dlg=dlg)

        self.button(row, '选择配图', choose)
        self.pill(row, '移除', remove)
        self.button(outer, '发布帖子', submit, True)
        title.setFocus()

    def publish(self):
        if not self.member():
            return
        dlg, outer_box = self.popup('发布推歌', 540, 640)
        _, box = _scroll(outer_box)
        cover_data = {'b64': '', 'mode': '', 'auto_title': '', 'pending': False, 'seq': 0}
        cover_queue = queue.SimpleQueue()
        cover_poll_state = {
            'seq': 0,
            'title': '',
            'artist': '',
            'deadline': 0.0,
            'worker_done': True,
            'wait_vinyl': False,
        }
        cover_timer = C.QTimer(dlg)
        cover_timer.setInterval(120)

        self.button(box, '✨ 一键填入当前正在听的歌', lambda: fill())
        song = _input(box, '歌名（必填）')
        artist = _input(box, '歌手（选填）')
        album = _input(box, '专辑（选填）')
        platform = W.QComboBox()
        platform.addItems(PLATFORMS)
        box.addWidget(platform)

        cover_line = _row(box)
        preview = W.QLabel()
        preview.setFixedSize(72, 72)
        preview.setObjectName('coverPreview')
        preview.setAlignment(C.Qt.AlignCenter)
        preview.setPixmap(_cover_placeholder(72, pal=self.palette))
        cover_line.addWidget(preview)
        cover_side = W.QVBoxLayout()
        cover_side.setSpacing(4)
        _label(cover_side, '歌曲封面', 'quiet', False)
        cover_hint = _label(cover_side, '', 'quiet', True)
        cover_buttons = W.QHBoxLayout()
        cover_buttons.setSpacing(6)
        choose_btn = self.button(cover_buttons, '选择封面', lambda: choose_cover())
        clear_btn = self.button(cover_buttons, '清除', lambda: clear_cover())
        cover_buttons.addStretch()
        cover_side.addLayout(cover_buttons)
        cover_side.addStretch()
        cover_line.addLayout(cover_side, 1)

        selected_tags = self._tag_editor(dlg, box, PRESET_TAGS)

        quote = W.QPlainTextEdit()
        quote.setPlaceholderText('精选歌词（选填，最多 180 字）')
        quote.setMaximumHeight(85)
        box.addWidget(quote)
        reason = W.QPlainTextEdit()
        reason.setPlaceholderText('为什么喜欢这首歌？写给乐友的推荐理由（4～1000 字）')
        box.addWidget(reason)

        def stop_cover_poll():
            try:
                cover_timer.stop()
            except RuntimeError:
                pass
            cover_data['pending'] = False
            cover_poll_state['worker_done'] = True
            cover_poll_state['wait_vinyl'] = False

        def sync_cover_ui():
            try:
                mode = cover_data['mode']
                if mode == 'auto':
                    cover_hint.setText('已自动读取当前歌曲封面')
                    cover_hint.setObjectName('notice')
                    choose_btn.setText('更换封面')
                    clear_btn.setVisible(True)
                    clear_btn.setEnabled(True)
                elif mode == 'manual':
                    cover_hint.setText('已选择自定义封面')
                    cover_hint.setObjectName('quiet')
                    choose_btn.setText('更换封面')
                    clear_btn.setVisible(True)
                    clear_btn.setEnabled(True)
                elif cover_data['pending']:
                    cover_hint.setText('正在自动读取当前歌曲封面…')
                    cover_hint.setObjectName('quiet')
                    choose_btn.setText('手动选择封面')
                    clear_btn.setVisible(True)
                    clear_btn.setEnabled(False)
                else:
                    cover_hint.setText('未检测到当前歌曲封面，可手动上传（选填）')
                    cover_hint.setObjectName('quiet')
                    choose_btn.setText('选择封面')
                    clear_btn.setVisible(False)
                    clear_btn.setEnabled(False)
                st = cover_hint.style()
                if st is not None:
                    st.unpolish(cover_hint)
                    st.polish(cover_hint)
            except RuntimeError:
                pass

        def apply_cover_pixmap(pix, mode, auto_title=''):
            if pix is None or not callable(getattr(pix, 'isNull', None)) or pix.isNull():
                raise ValueError('封面图片无效。')
            if getattr(pix, 'devicePixelRatio', lambda: 1.0)() != 1.0:
                pix = pix.copy()
                pix.setDevicePixelRatio(1.0)
            if pix.width() != 240 or pix.height() != 240:
                scaled = pix.scaled(240, 240, C.Qt.KeepAspectRatioByExpanding, C.Qt.SmoothTransformation)
                pix = scaled.copy(
                    max(0, (scaled.width() - 240) // 2),
                    max(0, (scaled.height() - 240) // 2),
                    240, 240)
            encoded = _encode_cover(pix)
            cover_data['b64'] = base64.b64encode(encoded).decode('ascii')
            cover_data['mode'] = mode
            cover_data['auto_title'] = str(auto_title or '').strip() if mode == 'auto' else ''
            cover_data['pending'] = False
            preview.setPixmap(_rounded_pixmap(pix, 72, 14))
            sync_cover_ui()
            return True

        def apply_cover_bytes(raw, mode, auto_title=''):
            if not isinstance(raw, (bytes, bytearray)) or not raw:
                raise ValueError('封面图片为空。')
            if len(raw) > 16 * 1024 * 1024:
                raise ValueError('请选择 16 MB 以内的图片。')
            pix = _square(bytes(raw), 240)
            return apply_cover_pixmap(pix, mode, auto_title=auto_title)

        def read_host_vinyl_pixmap(title, artist_name):
            try:
                t_title = str(title or '').strip()
                t_artist = str(artist_name or '').strip()
                if not t_title:
                    return None
                panel = _host_panel(self.host)
                if panel is None:
                    return None
                ambient = getattr(panel, 'h79_hero_ambient', None)
                if ambient is None:
                    return None
                pix = getattr(ambient, '_h87_cover', None)
                if pix is None or not callable(getattr(pix, 'isNull', None)) or pix.isNull():
                    return None
                id_fn = getattr(panel, '_track_identity', None)
                if not callable(id_fn):
                    return None
                expected = str(id_fn(t_title, t_artist) or '')
                actual = str(getattr(ambient, '_h87_cover_key', '') or '')
                if expected and actual == expected:
                    return pix
            except Exception:
                pass
            return None

        def try_apply_cover_result(result, t_title):
            if isinstance(result, dict):
                for key in ('cover_b64', 'b64'):
                    val = result.get(key)
                    if val:
                        try:
                            raw = _decode_cover_b64(val)
                            if raw and apply_cover_bytes(raw, 'auto', t_title):
                                return True
                        except Exception:
                            pass
                for key in ('cover_bytes', 'bytes', 'raw', 'data'):
                    val = result.get(key)
                    if isinstance(val, (bytes, bytearray)) and val:
                        try:
                            if apply_cover_bytes(val, 'auto', t_title):
                                return True
                        except Exception:
                            pass
                for key in ('cover_path', 'path'):
                    val = result.get(key)
                    if val:
                        try:
                            raw = _read_cover_file(val)
                            if raw and apply_cover_bytes(raw, 'auto', t_title):
                                return True
                        except Exception:
                            pass
                return False
            if isinstance(result, (bytes, bytearray)) and result:
                try:
                    return apply_cover_bytes(result, 'auto', t_title)
                except Exception:
                    return False
            if isinstance(result, str) and result.strip():
                try:
                    raw = _read_cover_file(result)
                    if raw and apply_cover_bytes(raw, 'auto', t_title):
                        return True
                except Exception:
                    pass
                try:
                    raw = _decode_cover_b64(result)
                    if raw and apply_cover_bytes(raw, 'auto', t_title):
                        return True
                except Exception:
                    pass
            return False

        def clear_cover(silent=False):
            cover_data['seq'] += 1
            stop_cover_poll()
            cover_data['b64'] = ''
            cover_data['mode'] = ''
            cover_data['auto_title'] = ''
            try:
                preview.setPixmap(_cover_placeholder(72, pal=self.palette))
            except RuntimeError:
                pass
            sync_cover_ui()
            if not silent:
                try:
                    dlg.notice.setText('已清除歌曲封面。')
                except RuntimeError:
                    pass

        def choose_cover():
            file, _ = W.QFileDialog.getOpenFileName(dlg, '选择歌曲封面', '',
                                                    '图片 (*.jpg *.jpeg *.png *.webp)')
            if not file:
                return
            try:
                with open(file, 'rb') as src:
                    raw = src.read(16 * 1024 * 1024 + 1)
                if len(raw) > 16 * 1024 * 1024:
                    raise ValueError('请选择 16 MB 以内的图片。')
                cover_data['seq'] += 1
                stop_cover_poll()
                apply_cover_bytes(raw, 'manual')
                dlg.notice.setText('封面已就绪，发布时会一起上传。')
            except (OSError, ValueError) as exc:
                dlg.notice.setText(str(exc) if isinstance(exc, ValueError) else '无法读取图片。')

        def poll_cover():
            if self.closed:
                stop_cover_poll()
                return
            try:
                if not dlg.isVisible():
                    stop_cover_poll()
                    return
                current_song = song.text().strip()
            except RuntimeError:
                stop_cover_poll()
                return
            if (cover_poll_state['seq'] != cover_data['seq']
                    or cover_data['mode'] == 'manual'
                    or current_song != cover_poll_state['title']):
                stop_cover_poll()
                sync_cover_ui()
                return
            while True:
                try:
                    res_seq, res_title, res_obj = cover_queue.get_nowait()
                except queue.Empty:
                    break
                if res_seq != cover_data['seq']:
                    continue
                cover_poll_state['worker_done'] = True
                if cover_data['mode'] == 'manual' or current_song != res_title:
                    stop_cover_poll()
                    sync_cover_ui()
                    return
                if res_obj is not None and try_apply_cover_result(res_obj, res_title):
                    stop_cover_poll()
                    return
            vpix = read_host_vinyl_pixmap(cover_poll_state['title'], cover_poll_state['artist'])
            if vpix is not None:
                try:
                    if apply_cover_pixmap(vpix, 'auto', cover_poll_state['title']):
                        stop_cover_poll()
                        return
                except Exception:
                    pass
            if ((cover_poll_state['worker_done'] and not cover_poll_state['wait_vinyl'])
                    or time.monotonic() >= cover_poll_state['deadline']):
                stop_cover_poll()
                sync_cover_ui()

        def load_track_cover(track, force_auto=True):
            track = track if isinstance(track, dict) else {}
            if not force_auto and cover_data['mode'] == 'manual':
                return False
            stop_cover_poll()
            cover_data['seq'] += 1
            my_seq = cover_data['seq']
            t_title = str(track.get('title') or '').strip()
            t_artist = str(track.get('artist') or '').strip()
            t_album = str(track.get('album') or '').strip()
            t_cover_url = str(track.get('cover_url') or '').strip()

            raw_b64 = track.get('cover_b64')
            if raw_b64:
                try:
                    raw = _decode_cover_b64(raw_b64)
                    if raw and apply_cover_bytes(raw, 'auto', t_title):
                        return True
                except Exception:
                    pass

            cpath = track.get('cover_path')
            if cpath:
                try:
                    raw = _read_cover_file(cpath)
                    if raw and apply_cover_bytes(raw, 'auto', t_title):
                        return True
                except Exception:
                    pass

            vpix = read_host_vinyl_pixmap(t_title, t_artist)
            if vpix is not None:
                try:
                    if apply_cover_pixmap(vpix, 'auto', t_title):
                        return True
                except Exception:
                    pass

            cover_data['b64'] = ''
            cover_data['mode'] = ''
            cover_data['auto_title'] = ''
            cover_data['pending'] = False
            try:
                preview.setPixmap(_cover_placeholder(72, pal=self.palette))
            except RuntimeError:
                pass

            fetcher = self.host.get('fetch_current_cover') if isinstance(self.host, dict) else None
            has_fetcher = callable(fetcher)
            is_pending_hint = bool(track.get('cover_pending'))
            if t_title and (is_pending_hint or t_cover_url or has_fetcher):
                cover_data['pending'] = True
                cover_poll_state.update(
                    seq=my_seq,
                    title=t_title,
                    artist=t_artist,
                    deadline=time.monotonic() + 4.0,
                    worker_done=not has_fetcher,
                    wait_vinyl=is_pending_hint or not has_fetcher,
                )
                sync_cover_ui()
                if has_fetcher:
                    def _fetch_worker():
                        result = None
                        try:
                            try:
                                result = fetcher(
                                    title=t_title, artist=t_artist,
                                    album=t_album, cover_url=t_cover_url)
                            except TypeError:
                                try:
                                    result = fetcher(
                                        title=t_title, artist=t_artist, cover_url=t_cover_url)
                                except TypeError:
                                    result = fetcher(t_title, t_artist)
                        except Exception:
                            result = None
                        cover_queue.put((my_seq, t_title, result))

                    threading.Thread(
                        target=_fetch_worker, daemon=True, name='CommunityCoverAuto').start()
                cover_timer.start()
                return False

            sync_cover_ui()
            return False

        def on_song_edited(_text=''):
            if cover_data['mode'] == 'auto' and song.text().strip() != cover_data['auto_title']:
                clear_cover(silent=True)
            elif cover_data['pending'] and song.text().strip() != cover_poll_state['title']:
                clear_cover(silent=True)

        def on_dlg_finished(*_):
            cover_data['seq'] += 1
            stop_cover_poll()

        def fill(auto_open=False):
            track_fn = self.host.get('get_current_track') if isinstance(self.host, dict) else None
            try:
                track = track_fn() if callable(track_fn) else {}
            except Exception:
                track = {}
            if not isinstance(track, dict) or not str(track.get('title') or '').strip():
                if not auto_open:
                    dlg.notice.setText('暂未识别到歌曲，请先播放一首歌，或手动填写。')
                else:
                    sync_cover_ui()
                return
            song.setText(str(track.get('title') or '').strip())
            artist.setText(str(track.get('artist') or '').strip())
            album.setText(str(track.get('album') or '').strip())
            raw_plat = str(track.get('platform') or '').strip()
            plat = raw_plat if raw_plat in PLATFORMS else _normalize_player_name(raw_plat)
            platform.setCurrentText(plat if plat in PLATFORMS else PLATFORMS[0])
            got_cover = load_track_cover(track, force_auto=True)
            if not auto_open:
                if got_cover:
                    dlg.notice.setText('已填入当前歌曲并自动读取封面。确认信息后，再点击发布。')
                elif cover_data['pending']:
                    dlg.notice.setText('已填入当前歌曲，正在自动读取封面…')
                else:
                    dlg.notice.setText('已填入当前歌曲。确认信息后，再点击发布。')

        def published(_):
            dlg.accept()
            self.search.clear()
            self.feed(0)

        def submit():
            data = dict(song_title=song.text().strip(), artist=artist.text().strip(), album=album.text().strip(),
                        platform=platform.currentText(), tags=list(selected_tags),
                        lyric_quote=quote.toPlainText().strip(), comment=reason.toPlainText().strip(),
                        source_client='pc')
            if cover_data['b64']:
                data['cover_b64'] = cover_data['b64']
            if not data['song_title'] or not 4 <= len(data['comment']) <= 1000:
                dlg.notice.setText('请填写歌名和 4～1000 字的推荐理由。')
            elif len(data['tags']) > 3 or len(data['lyric_quote']) > 180:
                dlg.notice.setText('最多添加 3 个标签，精选歌词不超过 180 字。')
            else:
                self.call('/posts', published, data, dlg=dlg)
        self.button(box, '发布到广场', submit, True)
        song.textEdited.connect(self.guard(on_song_edited))
        cover_timer.timeout.connect(self.guard(poll_cover))
        dlg.finished.connect(on_dlg_finished)
        sync_cover_ui()
        fill(auto_open=True)


def install(host_api):
    global _HOST, W, C, G, _DarkDialog
    if _HOST is host_api:
        return
    uninstall()
    _HOST = host_api
    qt = host_api['qt']
    W, C, G = qt['QtWidgets'], qt['QtCore'], qt['QtGui']

    class DarkDialog(W.QDialog):
        def __init__(self, parent=None, palette=None):
            super().__init__(parent)
            self._dwm_palette = palette

        def showEvent(self, event):
            _enable_dark_titlebar(self, getattr(self, '_dwm_palette', None) or _host_palette(_HOST))
            return super().showEvent(event)

    _DarkDialog = DarkDialog
    host_api['add_entry_button'](open_window)


def open_window():
    global _window
    if _HOST is None:
        return
    if _window is None:
        _window = Plaza(_HOST)
    else:
        _window.apply_theme()
    _window.dialog.show()
    _window.dialog.raise_()
    _window.dialog.activateWindow()


def uninstall():
    global _HOST, _window
    if _window is not None:
        _window.closed = True
        _window.dialog.close()
        _window = None
    if _HOST:
        _HOST['remove_entry_button']()
        _HOST = None
