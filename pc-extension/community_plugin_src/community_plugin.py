"""巴士乐友广场 · optional PC plugin. Importing or installing never performs I/O over the network."""
import base64
import json
import os
import queue
import re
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
USER_AGENT = 'LimbusLyric-Community-PC/1.1.0'
PLATFORMS = ('网易云音乐', 'QQ音乐', '酷狗音乐', 'SPlayer-Next', 'Spotify', 'Apple Music', '其他')
PLAYER_PREFS = ('自动匹配', '网易云音乐', 'QQ音乐', '酷狗音乐', 'Spotify', '网页直达')
PRESET_TAGS = ('燃曲', '治愈', '日语', '二次元', '纯音乐', '深夜', '怀旧', '欧美')
ALLOWED_SCHEMES = frozenset(('https', 'orpheus', 'qqmusic', 'kugou', 'spotify'))
BADGES = {
    'prism': ('#ff9cae', '#ffe4a1', '#92ffe0', '#a8c6ff', '#efacff', '#ff9cae'),
    'mythic': ('#df9347', '#fff5bd', '#f4be61'),
    'crimson': ('#fb7869', '#ffb291', '#f47794'),
    'violet': ('#b49cff', '#ebceff', '#b39af1'),
    'mint': ('#62d6be', '#beffde', '#79d8e3'),
    'rose': ('#dd8aa4', '#ffdae0', '#f3a8b0'),
    'gold': ('#f7c455', '#fff1a5', '#f1b750'),
}
TAG_COLORS = (
    ('#4a2438', '#ffb9c8'),
    ('#3e2b47', '#d9b6ff'),
    ('#243f42', '#9ee7d2'),
    ('#46332a', '#ffd2a1'),
    ('#3a334f', '#bcc8ff'),
    ('#4a2a2f', '#ffb1a8'),
)
STYLE = """
QDialog { background: #120f19; }
QWidget { color: #f6edf2; font: 14px 'Microsoft YaHei UI'; }
QScrollArea, QScrollArea QWidget#paper { background: transparent; border: 0; }
QFrame#hero {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,
        stop:0 #231628, stop:0.55 #2d1b32, stop:1 #1a1829);
    border: 1px solid rgba(227,167,179,82); border-radius: 18px;
}
QLabel#heroTitle { font-size: 22px; font-weight: bold; color: #fff4f2; }
QLabel#heroSub { font-size: 12px; color: #c9b5c8; }
QPushButton#heroPrimary {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
        stop:0 #f9c6cf, stop:0.55 #e3a7b3, stop:1 #c5a6ff);
    color: #24101d; border: 1px solid rgba(255,235,240,180); border-radius: 14px;
    padding: 9px 18px; font-weight: bold; font-size: 14px;
}
QPushButton#heroPrimary:hover {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
        stop:0 #ffd6de, stop:0.55 #efb7c3, stop:1 #d3baff);
    border-color: #fff4f8;
}
QPushButton#heroPrimary:pressed { background: #d492a1; }
QFrame#profileStrip {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #1d1626, stop:1 #181422);
    border: 1px solid rgba(235,222,255,30); border-radius: 14px;
}
QFrame#card {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,
        stop:0 #221a2b, stop:0.55 #1d1828, stop:1 #181523);
    border: 1px solid rgba(235,222,255,34); border-radius: 16px;
}
QFrame#card:hover {
    border: 1px solid rgba(227,167,179,130);
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,
        stop:0 #271d30, stop:0.55 #211a2e, stop:1 #1b1728);
}
QFrame#track {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #181322, stop:1 #1f172b);
    border: 1px solid rgba(227,167,179,52); border-radius: 13px;
}
QFrame#divider {
    background: rgba(255,255,255,16); max-height: 1px; min-height: 1px; border: 0;
}
QLabel { background: transparent; border: 0; }
QLabel#title { font-size: 20px; font-weight: bold; color: #fff2ef; }
QLabel#song { font-size: 18px; font-weight: bold; color: #fff6f2; }
QLabel#author { font-size: 14px; font-weight: bold; color: #f8ecf1; }
QLabel#admin {
    background: rgba(227,167,179,38); color: #ffd4de; border: 1px solid rgba(227,167,179,90);
    border-radius: 7px; padding: 1px 7px; font-size: 11px; font-weight: bold;
}
QLabel#quiet { color: #b2a5ba; font-size: 12px; }
QLabel#tag {
    background: rgba(227,167,179,34); border: 1px solid rgba(227,167,179,78); border-radius: 8px;
    padding: 2px 8px; color: #ffc8d4; font-size: 12px; font-weight: bold;
}
QLabel#platform {
    background: rgba(197,166,255,26); color: #dccaff; border: 1px solid rgba(197,166,255,68);
    border-radius: 8px; padding: 2px 8px; font-size: 11px;
}
QLabel#client {
    background: rgba(255,255,255,10); color: #a79ab2; border: 1px solid rgba(255,255,255,18);
    border-radius: 7px; padding: 2px 7px; font-size: 11px;
}
QLabel#quote {
    background: rgba(227,167,179,16);
    border-left: 3px solid #e3a7b3; border-radius: 8px;
    padding: 9px 13px; color: #f3cdd8; font-size: 13px;
}
QLabel#notice { color: #ffcfad; font-size: 13px; padding: 2px; }
QLabel#coverPreview {
    background: #171220; border: 1px solid rgba(227,167,179,72); border-radius: 12px;
}
QLineEdit, QPlainTextEdit, QComboBox, QAbstractItemView {
    background: #16121f; border: 1px solid rgba(235,222,255,44);
    padding: 7px 11px; border-radius: 10px; selection-background-color: #7d4563;
}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {
    border-color: #e3a7b3;
}
QLineEdit#search { border-radius: 15px; padding: 7px 14px; }
QComboBox#prefs { border-radius: 12px; padding: 5px 10px; font-size: 13px; }
QPushButton {
    background: rgba(255,255,255,14); border: 1px solid rgba(235,222,255,36);
    padding: 6px 12px; border-radius: 10px;
}
QPushButton:hover { border-color: rgba(227,167,179,140); background: rgba(227,167,179,34); }
QPushButton:pressed { background: rgba(227,167,179,52); }
QPushButton#primary, QPushButton:checked {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
        stop:0 #c86481, stop:1 #8d62b5); color: #fff;
    border: 1px solid rgba(255,214,226,150); font-weight: bold;
}
QPushButton#primary:hover { background: #d4728e; }
QPushButton#pill {
    background: rgba(255,255,255,12); border: 1px solid rgba(235,222,255,32);
    border-radius: 13px; padding: 5px 12px; font-size: 12px; color: #eee3ea;
}
QPushButton#pill:hover { border-color: rgba(227,167,179,140); background: rgba(227,167,179,32); }
QPushButton#tab {
    background: rgba(255,255,255,10); border: 1px solid rgba(235,222,255,26);
    border-radius: 14px; padding: 6px 13px; font-size: 13px; color: #d7cbd8;
}
QPushButton#tab:hover { border-color: rgba(227,167,179,120); color: #fff; background: rgba(227,167,179,28); }
QPushButton#tab:checked {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
        stop:0 #cf6886, stop:1 #9567bd);
    border: 1px solid rgba(255,215,228,175); color: #fff; font-weight: bold;
}
QPushButton#listen {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
        stop:0 #ffb682, stop:0.52 #f58c9b, stop:1 #de6aa1);
    color: #260d1b; border: 1px solid rgba(255,228,220,190); border-radius: 17px;
    padding: 7px 15px; font-weight: bold; font-size: 13px;
}
QPushButton#listen:hover {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
        stop:0 #ffc599, stop:0.52 #ff9eab, stop:1 #ea7ab0);
    border-color: #fff4ef;
}
QPushButton#listen:disabled {
    background: #3d2c3a; color: #bfa7b6; border-color: #5b4154;
}
QPushButton#action {
    background: transparent; border: 1px solid rgba(255,255,255,16);
    border-radius: 10px; padding: 4px 11px; font-size: 12px; color: #cbbdcd;
}
QPushButton#action:hover { border-color: rgba(227,167,179,120); background: rgba(227,167,179,24); color: #fff; }
QPushButton#action:checked {
    background: rgba(227,104,136,52); border-color: rgba(255,180,200,150); color: #ffe0ea; font-weight: bold;
}
QPushButton#tagToggle {
    background: rgba(255,255,255,10); border: 1px solid rgba(235,222,255,34);
    border-radius: 12px; padding: 5px 10px; font-size: 12px; color: #e2ceda;
}
QPushButton#tagToggle:hover { border-color: #e3a7b3; background: rgba(227,167,179,26); }
QPushButton#tagToggle:checked {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
        stop:0 #c45e80, stop:1 #875db4);
    border: 1px solid #ffc7d6; color: #fff; font-weight: bold;
}
QPushButton#tagChip {
    background: rgba(227,167,179,38); border: 1px solid rgba(227,167,179,110);
    border-radius: 11px; padding: 4px 10px; font-size: 12px; color: #ffd4df;
}
QPushButton#tagChip:hover { border-color: #ffe0e9; background: rgba(227,167,179,60); }
QPushButton:disabled { color: #8c7b8d; background: rgba(255,255,255,8); border-color: rgba(255,255,255,12); }
QMenu {
    background: #1c1525; border: 1px solid rgba(227,167,179,86);
    padding: 5px; border-radius: 10px;
}
QMenu::item { padding: 6px 18px; border-radius: 6px; }
QMenu::item:selected { background: rgba(227,167,179,44); }
QMenu::separator { height: 1px; background: rgba(255,255,255,18); margin: 4px 8px; }
QScrollBar:vertical { width: 8px; background: transparent; margin: 2px 0; }
QScrollBar::handle:vertical { background: rgba(227,167,179,88); min-height: 36px; border-radius: 4px; }
QScrollBar::handle:vertical:hover { background: rgba(227,167,179,145); }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
"""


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


def _enable_dark_titlebar(dialog):
    """Enable the native immersive dark title bar on Windows; never fatal on other hosts."""
    if os.name != 'nt':
        return False
    try:
        import ctypes
        hwnd = int(dialog.winId())
        dwm = ctypes.windll.dwmapi
        value = ctypes.c_int(1)
        for attribute in (20, 19):
            try:
                result = dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), ctypes.c_uint(attribute),
                    ctypes.byref(value), ctypes.sizeof(value))
                if result == 0:
                    return True
            except Exception:
                continue
    except Exception:
        return False
    return False


def _request(results, serial, base, method, path, payload, token):
    """The worker owns only plain data. No widget access, even during shutdown."""
    status = 0
    try:
        import requests
        headers = {'User-Agent': USER_AGENT}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        with requests.request(method, base + path, json=payload, headers=headers,
                              timeout=(5, 15), allow_redirects=False) as response:
            status = response.status_code
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError()
            error = '' if status == 200 and body.get('ok') else str(body.get('error') or '请求失败')
    except Exception:
        body, error = {}, '连接广场失败，请检查网络后重试。'
    results.put((serial, status, body, error))


def _captcha(svg):
    # Accept only the server's small inline vector drawing, never external resources.
    if len(svg) > 32768 or re.search(r'<!|href|url\(|<(?!/?(?:svg|rect|circle|path)\b)', svg, re.I):
        raise ValueError('验证码图片异常')
    data = svg.encode('utf-8')
    pix = G.QPixmap(164, 56)
    pix.fill(G.QColor('#241c30'))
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
        painter.setPen(G.QColor('#997999'))
        for x, y in re.findall(r'circle cx="(\d+)" cy="(\d+)"', svg):
            painter.drawPoint(int(x), int(y))
        for color, x, y, angle, path in glyphs:
            painter.save()
            painter.translate(int(x) + 12, int(y) + 17)
            painter.rotate(int(angle))
            for left, top in re.findall(r'M(\d+) (\d+)h5v5h-5z', path):
                painter.fillRect(int(left) - 12, int(top) - 17, 5, 5, G.QColor(color))
            painter.restore()
        painter.setPen(G.QColor('#99cf91aa'))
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


def _badge(row, title):
    if title:
        colors = BADGES.get(title['style'], BADGES['rose'])
        stops = ','.join('stop:%.3f %s' % (i / (len(colors) - 1), color) for i, color in enumerate(colors))
        label = _label(row, title['icon'] + ' ' + title['name'], wrap=False)
        label.setSizePolicy(W.QSizePolicy.Maximum, W.QSizePolicy.Fixed)
        label.setStyleSheet('color:#250f25; font-weight:bold; font-size:12px; border-radius:10px; padding:4px 10px;'
                            'border:1px solid rgba(255,240,245,150);'
                            'background:qlineargradient(x1:0,y1:0,x2:1,y2:0,' + stops + ');')
        row.setAlignment(label, C.Qt.AlignVCenter)


def _tag_chip(row, tag, index=0):
    background, foreground = TAG_COLORS[index % len(TAG_COLORS)]
    label = _label(row, '#' + str(tag), wrap=False)
    label.setStyleSheet('background:%s; color:%s; border:1px solid rgba(255,255,255,35);'
                        'border-radius:9px; padding:2px 8px; font-size:12px;' % (background, foreground))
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
        import requests
        with requests.get(_resource_url(base, path), timeout=(4, 8), stream=True,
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
    _fetch_image(results, base, path, 256 * 1024)


def _square(raw, side):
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
    scaled = size.scaled(side, side, C.Qt.KeepAspectRatioByExpanding)
    if max(scaled.width(), scaled.height()) > 8192:
        raise ValueError('图片比例过于狭长，请先裁剪。')
    if min(size.width(), size.height()) > side:
        reader.setScaledSize(scaled)
    image = reader.read()
    if image.isNull():
        raise ValueError('图片解码失败，请尝试 JPG 或 PNG 图片。')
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


def _vinyl_icon(side=64):
    """Self-drawn polished midnight vinyl placeholder used until a cover is available."""
    pix = G.QPixmap(side, side)
    pix.fill(C.Qt.transparent)
    painter = G.QPainter(pix)
    try:
        painter.setRenderHint(G.QPainter.Antialiasing)
        painter.setRenderHint(G.QPainter.SmoothPixmapTransform)
        clip = G.QPainterPath()
        clip.addRoundedRect(0, 0, side, side, max(4, side // 5), max(4, side // 5))
        painter.setClipPath(clip)
        backdrop = G.QLinearGradient(0, 0, side, side)
        backdrop.setColorAt(0, G.QColor('#2a1d35'))
        backdrop.setColorAt(1, G.QColor('#16111f'))
        painter.fillRect(0, 0, side, side, G.QBrush(backdrop))
        center = side / 2.0
        radius = side * 0.39
        painter.setPen(C.Qt.NoPen)
        painter.setBrush(G.QColor('#0d0a13'))
        painter.drawEllipse(C.QPointF(center, center), radius, radius)
        ring_pen = G.QPen(G.QColor(118, 91, 125, 95))
        ring_pen.setWidthF(max(1.0, side / 70.0))
        painter.setPen(ring_pen)
        painter.setBrush(C.Qt.NoBrush)
        for factor in (0.84, 0.68, 0.52):
            painter.drawEllipse(C.QPointF(center, center), radius * factor, radius * factor)
        label_radius = side * 0.15
        label_grad = G.QLinearGradient(center - label_radius, center - label_radius,
                                       center + label_radius, center + label_radius)
        label_grad.setColorAt(0, G.QColor('#ffd0b8'))
        label_grad.setColorAt(0.5, G.QColor('#f193b0'))
        label_grad.setColorAt(1, G.QColor('#a677dd'))
        painter.setPen(C.Qt.NoPen)
        painter.setBrush(G.QBrush(label_grad))
        painter.drawEllipse(C.QPointF(center, center), label_radius, label_radius)
        painter.setBrush(G.QColor('#191321'))
        painter.drawEllipse(C.QPointF(center, center), side * 0.035, side * 0.035)
        shine = G.QPen(G.QColor(255, 232, 244, 72))
        shine.setWidthF(max(1.2, side / 42.0))
        painter.setPen(shine)
        painter.setBrush(C.Qt.NoBrush)
        rect = C.QRectF(center - radius * 0.78, center - radius * 0.78, radius * 1.56, radius * 1.56)
        painter.drawArc(rect, 205 * 16, 70 * 16)
    finally:
        painter.end()
    return pix


def _cover_placeholder(side=72):
    pix = G.QPixmap(side, side)
    pix.fill(C.Qt.transparent)
    painter = G.QPainter(pix)
    try:
        painter.setRenderHint(G.QPainter.Antialiasing)
        clip = G.QPainterPath()
        clip.addRoundedRect(0, 0, side, side, max(4, side // 5), max(4, side // 5))
        painter.setClipPath(clip)
        gradient = G.QLinearGradient(0, 0, side, side)
        gradient.setColorAt(0, G.QColor('#33213d'))
        gradient.setColorAt(1, G.QColor('#1b1628'))
        painter.fillRect(0, 0, side, side, G.QBrush(gradient))
        painter.setPen(G.QColor('#e8b6cb'))
        font = painter.font()
        font.setPixelSize(int(side * 0.42))
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(pix.rect(), C.Qt.AlignCenter, '♪')
    finally:
        painter.end()
    return pix


def _encode_cover(pix):
    for quality in (90, 82, 74, 66, 58, 50, 42, 34, 26, 20):
        out = C.QBuffer()
        out.open(C.QIODevice.WriteOnly)
        if pix.save(out, 'JPEG', quality):
            data = bytes(out.data())
            if 0 < len(data) <= 140 * 1024:
                return data
    out = C.QBuffer()
    out.open(C.QIODevice.WriteOnly)
    if pix.save(out, 'PNG'):
        data = bytes(out.data())
        if 0 < len(data) <= 140 * 1024:
            return data
    raise ValueError('封面图片过大，请换一张更简洁的图片。')


def _portrait(user, image):
    pic = G.QPixmap(88, 88)
    pic.fill(C.Qt.transparent)
    painter = G.QPainter(pic)
    try:
        painter.setRenderHint(G.QPainter.Antialiasing)
        painter.setRenderHint(G.QPainter.SmoothPixmapTransform)
        colors = BADGES.get((user.get('title') or {}).get('style'), ('#c18ce3', '#ffd5da', '#b281d1'))
        ring = G.QConicalGradient(44, 44, 60)
        for i, color in enumerate(colors):
            ring.setColorAt(i / (len(colors) - 1), G.QColor(color))
        painter.setPen(C.Qt.NoPen)
        painter.setBrush(G.QBrush(ring))
        painter.drawEllipse(1, 1, 86, 86)
        painter.setBrush(G.QColor('#25162c'))
        painter.drawEllipse(6, 6, 76, 76)
        clip = G.QPainterPath()
        clip.addEllipse(9, 9, 70, 70)
        painter.setClipPath(clip)
        if image is not None:
            painter.drawPixmap(9, 9, 70, 70, image)
        else:
            gradient = G.QLinearGradient(9, 9, 79, 79)
            gradient.setColorAt(0, G.QColor('#ffc9d6'))
            gradient.setColorAt(1, G.QColor('#ac8ee4'))
            painter.fillPath(clip, G.QBrush(gradient))
            font = painter.font()
            font.setBold(True)
            font.setPixelSize(35)
            painter.setFont(font)
            painter.setPen(G.QColor('#261528'))
            painter.drawText(pic.rect(), C.Qt.AlignCenter, user['display_name'][:1])
    finally:
        painter.end()
    pic.setDevicePixelRatio(2)
    return pic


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


def _search_netease(query, title, artist):
    try:
        import requests
        response = requests.get(
            'https://music.163.com/api/search/get/web',
            params={'s': query, 'type': 1, 'offset': 0, 'limit': 6},
            headers={'Referer': 'https://music.163.com/', 'User-Agent': USER_AGENT},
            timeout=3.5)
        if response.status_code != 200:
            return ''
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
        return ''
    return ''


def _search_qq(query, title, artist):
    try:
        import requests
        response = requests.get(
            'https://c.y.qq.com/soso/fcgi-bin/client_search_cp',
            params={'w': query, 'format': 'json', 'n': 6, 'p': 1},
            headers={'Referer': 'https://y.qq.com/', 'User-Agent': USER_AGENT},
            timeout=3.5)
        if response.status_code != 200:
            return ''
        data = response.json()
        songs = (((data or {}).get('data') or {}).get('song') or {}).get('list') or []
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


def _resolve_song_url(title, artist, post_platform, pref_player):
    """Resolve a whitelisted listen target without touching widgets (safe for worker threads)."""
    title = str(title or '').strip()
    artist = str(artist or '').strip()
    query = (title + ' ' + artist).strip()
    pref = pref_player if pref_player in PLAYER_PREFS else '自动匹配'
    installed = {scheme: _protocol_installed(scheme)
                 for scheme in ('orpheus', 'qqmusic', 'kugou', 'spotify')}
    platform_map = {
        '网易云音乐': 'netease', 'QQ音乐': 'qq', '酷狗音乐': 'kugou',
        'Spotify': 'spotify', 'Apple Music': 'apple',
    }
    fallback_platform = platform_map.get(post_platform)
    if not fallback_platform:
        if installed['orpheus']:
            fallback_platform = 'netease'
        elif installed['qqmusic']:
            fallback_platform = 'qq'
        elif installed['kugou']:
            fallback_platform = 'kugou'
        elif installed['spotify']:
            fallback_platform = 'spotify'
        else:
            fallback_platform = 'netease'
    if pref == '网页直达':
        return _web_search_url(fallback_platform, query), {
            'netease': '网易云音乐', 'qq': 'QQ音乐', 'kugou': '酷狗音乐',
            'spotify': 'Spotify', 'apple': 'Apple Music'
        }.get(fallback_platform, '网易云音乐')
    if pref == '自动匹配':
        platform = fallback_platform
    else:
        platform = platform_map.get(pref, fallback_platform)
    if platform == 'netease':
        ident = _search_netease(query, title, artist)
        if ident:
            if installed['orpheus']:
                return 'orpheus://song/' + ident, '网易云音乐'
            return 'https://music.163.com/#/song?id=' + ident, '网易云音乐'
        return 'https://music.163.com/#/search/m/?s=' + quote(query), '网易云音乐'
    if platform == 'qq':
        mid = _search_qq(query, title, artist)
        if mid:
            return 'https://y.qq.com/n/ryqq/songDetail/' + mid, 'QQ音乐'
        return 'https://y.qq.com/n/ryqq/search?w=' + quote(query), 'QQ音乐'
    if platform == 'kugou':
        return ('https://www.kugou.com/yy/html/search.html#searchType=song&searchKeyWord='
                + quote(query)), '酷狗音乐'
    if platform == 'spotify':
        if installed['spotify']:
            return 'spotify:search:' + quote(query), 'Spotify'
        return 'https://open.spotify.com/search/' + quote(query), 'Spotify'
    if platform == 'apple':
        return 'https://music.apple.com/search?term=' + quote(query), 'Apple Music'
    return 'https://music.163.com/#/search/m/?s=' + quote(query), '网易云音乐'


class Plaza:
    def __init__(self, host):
        global _HISTORY
        self.host = host
        self.path = Path(host['config_dir']) / 'session.json'
        self.prefs_path = Path(host['config_dir']) / 'prefs.json'
        self.token = _session(self.path)
        self.profile = None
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
        self.closed = False
        self.serial = self.tab = 0
        self.dialog = _DarkDialog()
        self.dialog.setWindowTitle('巴士乐友广场')
        self.dialog.setWindowFlags(
            C.Qt.Window | C.Qt.WindowTitleHint | C.Qt.WindowMinimizeButtonHint |
            C.Qt.WindowMaximizeButtonHint | C.Qt.WindowCloseButtonHint)
        self.dialog.setAttribute(C.Qt.WA_DeleteOnClose)
        self.dialog.setStyleSheet(STYLE)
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

        self.account_card = W.QFrame()
        self.account_card.setObjectName('profileStrip')
        box.addWidget(self.account_card)
        self.account = W.QHBoxLayout(self.account_card)
        self.account.setContentsMargins(14, 8, 14, 8)
        self.account.setSpacing(10)

        filters = _row(box)
        self.tabs = []
        for index, title in enumerate(('最新推荐', '热门推歌', '🏆 周榜', '👑 月榜')):
            btn = self.button(filters, title, lambda i=index: self.feed(i))
            btn.setCheckable(True)
            btn.setObjectName('tab')
            self.tabs.append(btn)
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
        self.prefs_combo.setMaximumWidth(122)
        self.prefs_combo.setToolTip('点击「▶ 一键收听」时优先使用的播放器')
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
        self.page = 1
        self.account_bar()
        if self.token:
            self.call('/me', self.restored, key='profile', failed=self.feed)
        else:
            self.feed()

    def load_prefs(self):
        try:
            obj = json.loads(self.prefs_path.read_text(encoding='utf-8'))
            player = obj.get('player') if isinstance(obj, dict) else ''
        except (OSError, ValueError, TypeError):
            player = ''
        return player if player in PLAYER_PREFS else '自动匹配'

    def save_prefs(self, player):
        if player not in PLAYER_PREFS:
            player = '自动匹配'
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
        self.timer.stop()
        self.avatar_timer.stop()
        self.listen_timer.stop()
        self.avatar_pool.shutdown(wait=False, cancel_futures=True)
        self.avatar_pending.clear()
        self.avatar_cache.clear()
        self.cover_pending.clear()
        self.cover_cache.clear()
        self.pending.clear()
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
        dlg = _DarkDialog(parent or self.dialog)
        dlg.setAttribute(C.Qt.WA_DeleteOnClose)
        dlg.setWindowFlags(C.Qt.Dialog | C.Qt.WindowTitleHint | C.Qt.WindowCloseButtonHint)
        dlg.setWindowModality(C.Qt.WindowModal)
        dlg.setWindowTitle(title)
        dlg.setStyleSheet(STYLE)
        dlg.resize(width, height)
        outer = W.QVBoxLayout(dlg)
        outer.setContentsMargins(18, 16, 18, 16)
        _label(outer, title, 'song')
        box = W.QVBoxLayout()
        outer.addLayout(box, 1)
        dlg.notice = _label(outer, '', 'notice')
        dlg.show()
        return dlg, box

    def call(self, path, success, data=None, *, method=None, key=None, dlg=None, failed=None):
        if self.closed:
            return
        method = method or ('GET' if data is None else 'POST')
        key = key or (method, path)
        if key in self.pending and method != 'GET':
            return
        target = dlg or self.dialog
        notice = dlg.notice if dlg else self.notice
        if len(self.inflight) >= 10:
            notice.setText('还有请求正在处理，请稍候。')
            if failed and method == 'POST' and path.endswith('/like'):
                failed()
            return
        self.serial += 1
        serial = self.serial
        thread = threading.Thread(target=_request, daemon=True,
                                  args=(self.results, serial, self.host['api_base'], method, path, data, self.token))
        thread.start()
        self.inflight.add(serial)
        self.pending[key] = (serial, target, notice, success, failed)
        if method != 'GET':
            notice.setText('正在提交…')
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

    def avatar(self, row, user):
        label = W.QLabel()
        label.setFixedSize(44, 44)
        row.addWidget(label)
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
                self.avatar_pending[path].append((label, user))
        label.setPixmap(_portrait(user, image))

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
        if image is None:
            holder.setPixmap(_vinyl_icon(side))
        elif side == 64:
            holder.setPixmap(image)
        else:
            holder.setPixmap(image.scaled(side, side, C.Qt.KeepAspectRatio, C.Qt.SmoothTransformation))
        return holder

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
            for label, user in self.avatar_pending.pop(path, []):
                try:
                    label.setPixmap(_portrait(user, image))
                except RuntimeError:
                    pass  # The user has already switched pages.
        while True:
            try:
                path, raw = self.cover_results.get_nowait()
            except queue.Empty:
                break
            try:
                image = _rounded_pixmap(_square(raw, 64), 64, 12)
            except Exception:
                image = None
            self.cover_cache[path] = (time.monotonic() + (300 if image is not None else 20), image)
            if len(self.cover_cache) > 96:
                self.cover_cache.popitem(last=False)
            for label, side in self.cover_pending.pop(path, []):
                try:
                    if image is None:
                        label.setPixmap(_vinyl_icon(side))
                    elif side == 64:
                        label.setPixmap(image)
                    else:
                        label.setPixmap(image.scaled(side, side, C.Qt.KeepAspectRatio, C.Qt.SmoothTransformation))
                except RuntimeError:
                    pass
        if not self.avatar_pending and not self.cover_pending:
            self.avatar_timer.stop()

    def poll_listen(self):
        while True:
            try:
                button, title, url, label = self.listen_results.get_nowait()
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
            opened = False
            scheme = ''
            try:
                qurl = C.QUrl(str(url))
                scheme = qurl.scheme().lower()
                if scheme in ALLOWED_SCHEMES and qurl.isValid() and not qurl.isEmpty():
                    opened = bool(G.QDesktopServices.openUrl(qurl))
            except Exception:
                opened = False
            if opened:
                if scheme == 'https':
                    self.notice.setText('已打开%s查找《%s》' % (label, title))
                else:
                    self.notice.setText('已唤起%s打开《%s》' % (label, title))
            else:
                self.notice.setText('未能打开播放器或网页，请稍后再试。')
        if self.listen_inflight <= 0:
            self.listen_timer.stop()

    def _resolve_and_open_song(self, title, artist, post_platform, pref_player, button=None):
        if self.closed:
            return
        if button is not None:
            try:
                button.setEnabled(False)
                button.setText('查找中…')
            except RuntimeError:
                button = None
        self.listen_inflight += 1

        def worker():
            try:
                url, label = _resolve_song_url(title, artist, post_platform, pref_player)
            except Exception:
                url, label = '', ''
            self.listen_results.put((button, title, url, label))

        threading.Thread(target=worker, daemon=True, name='CommunityListen').start()
        if not self.listen_timer.isActive():
            self.listen_timer.start(75)

    def listen_button(self, post):
        btn = W.QPushButton('▶ 一键收听')
        btn.setObjectName('listen')
        btn.setMinimumWidth(112)
        btn.setFixedHeight(36)
        btn.setCursor(C.Qt.PointingHandCursor)

        def trigger():
            pref = self.prefs_combo.currentText() if getattr(self, 'prefs_combo', None) is not None else '自动匹配'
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
                image.setIcon(G.QIcon(_captcha(data['svg'])))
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

    def feed(self, tab=None, page=1):
        if self.closed:
            return
        if tab is not None:
            self.tab = tab
        self.page = max(1, page)
        for i, button in enumerate(self.tabs):
            button.setChecked(i == self.tab)
        self.prev.setEnabled(False)
        self.next.setEnabled(False)
        self.counter.setText('')
        self.notice.setText('正在读取推荐…')
        query = self.search.text().strip()
        board = self.tab >= 2
        if board:
            path = '/leaderboard?period=' + ('week' if self.tab == 2 else 'month')
        else:
            path = '/posts?' + urlencode(dict(tab='hot' if self.tab else 'latest', page=self.page,
                                              limit=20, q=query))

        def loaded(data):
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
                self.post(post, rank if board else None)
                shown += 1
            if not shown:
                _label(self.listing, '没有找到匹配的歌曲，换个关键词试试。' if query else
                       '这里还没有推荐，欢迎分享你喜欢的第一首歌。', 'quiet')
            self.prev.setEnabled(not board and self.page > 1)
            self.next.setEnabled(bool(data.get('has_more')))
            self.counter.setText('第 %d 页' % self.page if not board else '榜内搜索 · Top 20')
            self.notice.setText('共显示 %d 首推荐' % shown)

        def retry():
            self.prev.setEnabled(not board and self.page > 1)
        _clear(self.listing)
        self.call(path, loaded, key='feed', failed=retry)

    def rankings(self, data):
        period = '本周' if self.tab == 2 else '本月'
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

    def post(self, post, rank):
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
                _tag_chip(tags_line, tag, index)
            tags_line.addStretch()
            info.addLayout(tags_line)
        info.addStretch()
        bar.addLayout(info, 1)
        listen = self.listen_button(post)
        bar.addWidget(listen, 0, C.Qt.AlignVCenter)

        if post.get('lyric_quote'):
            _label(inner, '“ ' + post['lyric_quote'] + ' ”', 'quote')
        if post.get('comment'):
            _label(inner, post['comment'])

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
                self.notice.setText('这是你自己的推荐，可以给其他乐友的分享点赞。')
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
        comment_btn = self.button(actions, '评论 %d' % post.get('comment_count', 0), lambda: self.comments(post))
        comment_btn.setObjectName('action')
        report_btn = self.button(actions, '举报', lambda: self.report('post', pid))
        report_btn.setObjectName('action')
        if self.can_delete(post['author']):
            delete_btn = self.button(actions, '删除', lambda: self.remove('posts', pid, self.dialog,
                                                                    lambda: self.feed(page=self.page)))
            delete_btn.setObjectName('action')

    def remove(self, kind, ident, parent, refresh):
        dlg, box = self.popup('确认删除', 340, 170, parent)
        _label(box, '删除后无法恢复，确定继续吗？')

        def done(_):
            dlg.accept()
            refresh()
        self.button(box, '确认删除', lambda: self.call('/%s/%d' % (kind, ident), done,
                                                       method='DELETE', dlg=dlg), True)

    def comments(self, post):
        dlg, box = self.popup('评论 · ' + post['song_title'], 580, 527)
        path = '/posts/%d/comments' % post['id']
        area, items = _scroll(box)
        row = _row(box)
        dlg.page = 1
        prev = self.button(row, '上一页', lambda: load(dlg.page - 1))
        count = _label(row, '', 'quiet')
        more = self.button(row, '下一页', lambda: load(dlg.page + 1))

        def load(page):
            def loaded(data):
                dlg.page = page
                _clear(items)
                area.verticalScrollBar().setValue(0)
                count.setText('第 %d 页' % page)
                prev.setEnabled(page > 1)
                more.setEnabled(data['has_more'])
                if not data['comments']:
                    _label(items, '暂时没有评论。', 'quiet')
                for entry in data['comments']:
                    card = _card(items)
                    _author(self, card, entry['author'])
                    _label(card, entry['content'])
                    actions = _row(card)
                    _label(actions, time.strftime('%m-%d %H:%M', time.localtime(entry['created_at'])), 'quiet')
                    actions.addStretch()
                    if self.profile:
                        self.button(actions, '举报', lambda cid=entry['id']: self.report('comment', cid, dlg))
                    if self.can_delete(entry['author']):
                        self.button(actions, '删除', lambda cid=entry['id']: self.remove(
                            'comments', cid, dlg, lambda: load(dlg.page)))
            self.call(path + '?page=%d&limit=20' % max(1, page), loaded, key='comments', dlg=dlg)

        if self.profile:
            compose = _row(box)
            content = _input(compose, '写下你的想法 · 2～400 字', 400)

            def added(_):
                content.clear()
                load((post['comment_count'] + 1 + 19) // 20)
                post['comment_count'] += 1
            self.button(compose, '发表评论', lambda: self.call(
                path, added, {'content': content.text().strip()}, dlg=dlg), True)
        else:
            self.button(box, '登录后参与评论', lambda: (dlg.close(), self.member()))
        dlg.finished.connect(self.guard(lambda: self.feed(page=self.page) if self.dialog.isVisible() else None))
        load(1)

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

    def publish(self):
        if not self.member():
            return
        dlg, outer_box = self.popup('发布推歌', 540, 640)
        _, box = _scroll(outer_box)
        selected_tags = []
        custom_tags = []
        cover_data = {'b64': ''}
        preset_buttons = {}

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
        preview.setPixmap(_cover_placeholder(72))
        cover_line.addWidget(preview)
        cover_side = W.QVBoxLayout()
        cover_side.setSpacing(5)
        _label(cover_side, '歌曲封面（选填）', 'quiet', False)
        cover_buttons = W.QHBoxLayout()
        cover_buttons.setSpacing(6)
        choose_btn = self.button(cover_buttons, '选择封面', lambda: choose_cover())
        clear_btn = self.button(cover_buttons, '清除', lambda: clear_cover())
        cover_side.addLayout(cover_buttons)
        cover_side.addStretch()
        cover_line.addLayout(cover_side)
        cover_line.addStretch()

        tag_count = _label(box, '歌曲标签 0 / 3', 'quiet', False)
        tag_grid = W.QGridLayout()
        tag_grid.setSpacing(6)
        for index, name in enumerate(PRESET_TAGS):
            btn = W.QPushButton('#' + name)
            btn.setObjectName('tagToggle')
            btn.setCheckable(True)
            btn.setCursor(C.Qt.PointingHandCursor)
            btn.clicked.connect(self.guard(lambda checked=False, n=name: toggle_preset(n)))
            tag_grid.addWidget(btn, index // 4, index % 4)
            preset_buttons[name] = btn
        box.addLayout(tag_grid)
        custom_row = _row(box)
        tag_input = _input(custom_row, '自定义标签，按回车添加', 16)
        tag_input.returnPressed.connect(self.guard(lambda: add_custom()))
        add_btn = self.button(custom_row, '+ 添加', lambda: add_custom())
        chips_row = _row(box)

        quote = W.QPlainTextEdit()
        quote.setPlaceholderText('精选歌词（选填，最多 180 字）')
        quote.setMaximumHeight(85)
        box.addWidget(quote)
        reason = W.QPlainTextEdit()
        reason.setPlaceholderText('为什么喜欢这首歌？写给乐友的推荐理由（4～1000 字）')
        box.addWidget(reason)

        def refresh_tags():
            for name, button in preset_buttons.items():
                button.setChecked(name in selected_tags)
            tag_count.setText('歌曲标签 %d / 3' % len(selected_tags))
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
            if value not in PRESET_TAGS:
                custom_tags.append(value)
            tag_input.clear()
            refresh_tags()
            dlg.notice.setText('已添加标签 #%s' % value)

        def clear_cover():
            cover_data['b64'] = ''
            preview.setPixmap(_cover_placeholder(72))
            dlg.notice.setText('已清除歌曲封面。')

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
                pix = _square(raw, 240)
                encoded = _encode_cover(pix)
                cover_data['b64'] = base64.b64encode(encoded).decode('ascii')
                preview.setPixmap(_rounded_pixmap(pix, 72, 14))
                dlg.notice.setText('封面已就绪，发布时会一起上传。')
            except (OSError, ValueError) as exc:
                dlg.notice.setText(str(exc) if isinstance(exc, ValueError) else '无法读取图片。')

        refresh_tags()

        def fill():
            track = self.host['get_current_track']()
            if not track.get('title'):
                dlg.notice.setText('暂未识别到歌曲，请先播放一首歌，或手动填写。')
                return
            song.setText(track['title'])
            artist.setText(track['artist'])
            album.setText(track['album'])
            platform.setCurrentText(track['platform'])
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


def install(host_api):
    global _HOST, W, C, G, _DarkDialog
    if _HOST is host_api:
        return
    uninstall()
    _HOST = host_api
    qt = host_api['qt']
    W, C, G = qt['QtWidgets'], qt['QtCore'], qt['QtGui']

    class DarkDialog(W.QDialog):
        def showEvent(self, event):
            _enable_dark_titlebar(self)
            return super().showEvent(event)

    _DarkDialog = DarkDialog
    host_api['add_entry_button'](open_window)


def open_window():
    global _window
    if _HOST is None:
        return
    if _window is None:
        _window = Plaza(_HOST)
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
