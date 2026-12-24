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
from pathlib import Path
from urllib.parse import urlencode

_HOST = _window = None
PLATFORMS = ('网易云音乐', 'QQ音乐', '酷狗音乐', 'SPlayer-Next', 'Spotify', 'Apple Music', '其他')
BADGES = {
    'prism': ('#ff9cae', '#ffe4a1', '#92ffe0', '#a8c6ff', '#efacff', '#ff9cae'),
    'mythic': ('#df9347', '#fff5bd', '#f4be61'),
    'crimson': ('#fb7869', '#ffb291', '#f47794'),
    'violet': ('#b49cff', '#ebceff', '#b39af1'),
    'mint': ('#62d6be', '#beffde', '#79d8e3'),
    'rose': ('#dd8aa4', '#ffdae0', '#f3a8b0'),
    'gold': ('#f7c455', '#fff1a5', '#f1b750'),
}
STYLE = """
QDialog { background: #17131d; }
QWidget { color: #f9edf1; font: 14px 'Microsoft YaHei UI'; }
QScrollArea, QScrollArea QWidget#paper { background:transparent; border:0; }
QFrame#card { background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #30222e,stop:1 #221f32);
 border:1px solid #513546; border-radius:14px; }
QLabel {background: transparent; border:0;}
QLabel#title {font-size:22px; font-weight:bold; color:#ffe4d9;}
QLabel#song {font-size:19px; font-weight:bold; color:#fff3ed;}
QLabel#quiet {color:#c3b2c9; font-size:13px;}
QLabel#tag {background:#483144; border-radius:7px; padding:4px 8px; color:#ffc3cd;}
QLabel#quote {background:#211a27; border-left:3px solid #ed91aa; padding:10px; color:#f7cedf;}
QLabel#notice {color:#ffcdad; padding:3px;}
QLineEdit, QPlainTextEdit, QComboBox, QAbstractItemView { background:#191520; border:1px solid #583d55;
 padding:7px; border-radius:7px; selection-background-color:#834765; }
QPushButton {background:#392a3e; border:1px solid #60415d; padding:6px 11px; border-radius:8px;}
QPushButton:hover {border-color:#ea99b3; background:#513446;}
QPushButton#primary, QPushButton:checked {background:qlineargradient(x1:0,y1:0,x2:1,y2:0,
 stop:0 #b04365,stop:1 #834696); color:white; border:1px solid #f3a5ba; font-weight:bold;}
QPushButton#primary:hover {background:#b74670;}
QPushButton:disabled {color:#af96a9; background:#382e3b;}
QScrollBar:vertical {width:10px; background:transparent;}
QScrollBar::handle:vertical {background:#80526b; min-height:30px; border-radius:4px;}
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


def _request(results, serial, base, method, path, payload, token):
    """The worker owns only plain data. No widget access, even during shutdown."""
    status = 0
    try:
        import requests
        headers = {'User-Agent': 'LimbusLyric-Community-PC/1.0.0'}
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
    box.addWidget(label)
    return label


def _badge(row, title):
    if title:
        colors = BADGES.get(title['style'], BADGES['rose'])
        stops = ','.join('stop:%.3f %s' % (i / (len(colors) - 1), color) for i, color in enumerate(colors))
        label = _label(row, title['icon'] + ' ' + title['name'])
        label.setStyleSheet('color:#250f25; font-weight:bold; border-radius:9px; padding:4px 9px;'
                            'background:qlineargradient(x1:0,y1:0,x2:1,y2:0,' + stops + ');')


def _fetch_avatar(results, base, path):
    """Only fetch a validated resource under the API origin. Never send a session."""
    raw = b''
    try:
        import requests
        with requests.get(base + path, timeout=(4, 8), stream=True, allow_redirects=False) as response:
            mime = response.headers.get('Content-Type', '').split(';')[0].strip()
            if response.status_code != 200 or mime not in ('image/png', 'image/jpeg', 'image/webp'):
                return
            data = bytearray()
            for part in response.iter_content(16384):
                if len(data) + len(part) > 128 * 1024:
                    return
                data.extend(part)
            raw = bytes(data)
    except Exception:
        pass
    finally:
        results.put((path, raw))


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
    box.addWidget(frame)
    inner = W.QVBoxLayout(frame)
    inner.setContentsMargins(16, 12, 16, 12)
    inner.setSpacing(9)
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
    inner.setContentsMargins(0, 0, 6, 0)
    inner.setSpacing(12)
    area.setWidget(page)
    box.addWidget(area, 1)
    return area, inner


class Plaza:
    def __init__(self, host):
        self.host = host
        self.path = Path(host['config_dir']) / 'session.json'
        self.token = _session(self.path)
        self.profile = None
        self.results = queue.SimpleQueue()
        self.avatar_cache = OrderedDict()
        self.avatar_pending = {}
        self.avatar_results = queue.SimpleQueue()
        self.avatar_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix='CommunityAvatar')
        self.pending = {}
        self.inflight = set()
        self.closed = False
        self.serial = self.tab = 0
        self.dialog = W.QDialog()
        self.dialog.setWindowTitle('巴士乐友广场')
        self.dialog.setAttribute(C.Qt.WA_DeleteOnClose)
        self.dialog.setStyleSheet(STYLE)
        self.dialog.resize(898, 678)
        self.dialog.finished.connect(self.shutdown)
        self.timer = C.QTimer(self.dialog)
        self.timer.timeout.connect(self.poll)
        self.avatar_timer = C.QTimer(self.dialog)
        self.avatar_timer.timeout.connect(self.poll_avatars)
        box = W.QVBoxLayout(self.dialog)
        box.setContentsMargins(18, 15, 18, 12)
        box.setSpacing(12)
        header = _row(box)
        _label(header, '♫  巴士乐友广场', 'title', False)
        header.addStretch()
        self.account = _row(box)
        self.button(header, '＋ 发布推歌', self.publish, True)
        filters = _row(box)
        self.tabs = []
        for index, title in enumerate(('最新推荐', '热门推歌', '🏆 周榜', '👑 月榜')):
            btn = self.button(filters, title, lambda i=index: self.feed(i))
            btn.setCheckable(True)
            self.tabs.append(btn)
        self.search = _input(filters, '搜索歌曲 / 歌手 / 标签', 100)
        self.search.returnPressed.connect(self.guard(self.feed))
        self.button(filters, '搜索 / 刷新', self.feed)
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

    def restored(self, profile):
        self.account_bar(profile)
        self.feed()

    def shutdown(self, *_):
        global _window
        self.closed = True
        self.timer.stop()
        self.avatar_timer.stop()
        self.avatar_pool.shutdown(wait=False, cancel_futures=True)
        self.avatar_pending.clear()
        self.avatar_cache.clear()
        self.pending.clear()
        self.token = ''
        if _window is self:
            _window = None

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

    def popup(self, title, width=440, height=285, parent=None):
        dlg = W.QDialog(parent or self.dialog)
        dlg.setAttribute(C.Qt.WA_DeleteOnClose)
        dlg.setWindowModality(C.Qt.WindowModal)
        dlg.setWindowTitle(title)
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
        if not self.avatar_pending:
            self.avatar_timer.stop()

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

    def account_bar(self, profile=None):
        self.profile = profile
        _clear(self.account)
        if profile:
            user = profile['user']
            self.avatar(self.account, user)
            name = _label(self.account, user['display_name'])
            name.setToolTip('@' + user['username'])
            _badge(self.account, profile.get('current_title'))
            titles = W.QComboBox()
            titles.setMaximumWidth(170)
            titles.addItem('不佩戴头衔', None)
            for title in profile['titles']:
                titles.addItem(title['icon'] + ' ' + title['name'], title['id'])
            titles.setCurrentIndex(max(0, titles.findData((user.get('title') or {}).get('id'))))
            titles.activated.connect(self.guard(lambda: self.equip(titles.currentData())))
            self.account.addWidget(titles)
            self.account.addStretch()
            self.button(self.account, '更换头像', self.change_avatar)
            if user.get('avatar_url'):
                self.button(self.account, '恢复默认', lambda: self.change_avatar(True))
        if self.token:
            if not profile:
                self.button(self.account, '读取账号', lambda: self.call('/me', self.restored, key='profile'))
            self.button(self.account, '登出', self.logout)
        else:
            self.button(self.account, '登录', self.login)
            self.button(self.account, '注册', lambda: self.login(True))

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
            _label(box, '      ♥ %d   ·   最佳推荐  %s   %s' %
                   (item['like_count'], best['song_title'], best['artist']), 'quiet')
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
        box = _card(self.listing)
        head = _row(box)
        if rank:
            _label(head, '%02d' % rank, 'tag', False)
        if post['pinned']:
            _label(head, '置顶', 'tag', False)
        _label(head, post['song_title'], 'song')
        head.addStretch()
        _label(head, post['platform'], 'tag', False)
        client = {'web': '网页', 'pc': 'PC 插件', 'android': 'Android 插件'}.get(post['source_client'], '其他')
        _label(head, client, 'quiet', False)
        meta = [post['artist'], post['album']] + ['#' + t for t in post['tags']]
        if any(meta):
            _label(box, '   ·   '.join(filter(None, meta)), 'quiet')
        if post['lyric_quote']:
            _label(box, '“ ' + post['lyric_quote'] + ' ”', 'quote')
        _label(box, post['comment'])
        _author(self, box, post['author'])
        actions = _row(box)
        _label(actions, time.strftime('%Y-%m-%d %H:%M', time.localtime(post['created_at'])), 'quiet')
        actions.addStretch()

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
        like.setCheckable(True)
        liked(post)
        self.button(actions, '评论 %d' % post['comment_count'], lambda: self.comments(post))
        self.button(actions, '举报', lambda: self.report('post', pid))
        if self.can_delete(post['author']):
            self.button(actions, '删除', lambda: self.remove('posts', pid, self.dialog,
                                                       lambda: self.feed(page=self.page)))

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
        dlg, box = self.popup('发布推歌', 494, 550)
        self.button(box, '✨ 一键填入当前正在听的歌', lambda: fill())
        song = _input(box, '歌名（必填）')
        artist = _input(box, '歌手（选填）')
        album = _input(box, '专辑（选填）')
        platform = W.QComboBox()
        platform.addItems(PLATFORMS)
        box.addWidget(platform)
        tags = _input(box, '标签 · 最多 3 个，用空格或逗号隔开', 60)
        quote = W.QPlainTextEdit()
        quote.setPlaceholderText('精选歌词（选填，最多 180 字）')
        quote.setMaximumHeight(85)
        box.addWidget(quote)
        reason = W.QPlainTextEdit()
        reason.setPlaceholderText('为什么喜欢这首歌？写给乐友的推荐理由（4～1000 字）')
        box.addWidget(reason)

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
                        platform=platform.currentText(), tags=re.findall(r'[^\s,，]+', tags.text()),
                        lyric_quote=quote.toPlainText().strip(), comment=reason.toPlainText().strip(), source_client='pc')
            if not data['song_title'] or not 4 <= len(data['comment']) <= 1000:
                dlg.notice.setText('请填写歌名和 4～1000 字的推荐理由。')
            elif len(data['tags']) > 3 or len(data['lyric_quote']) > 180:
                dlg.notice.setText('最多添加 3 个标签，精选歌词不超过 180 字。')
            else:
                self.call('/posts', published, data, dlg=dlg)
        self.button(box, '发布到广场', submit, True)


def install(host_api):
    global _HOST, W, C, G
    if _HOST is host_api:
        return
    uninstall()
    _HOST = host_api
    qt = host_api['qt']
    W, C, G = qt['QtWidgets'], qt['QtCore'], qt['QtGui']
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
