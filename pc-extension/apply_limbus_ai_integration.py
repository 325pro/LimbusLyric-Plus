"""Apply the SPlayer-Next AI integration to a copy of limbus_ext_manager.py."""

import argparse
import base64
import os
from pathlib import Path
import re
import tempfile
import textwrap


PLUGIN_ID = 'limbus.ai.assistant'
EMBED_START = '# BEGIN LimbusLyric SPlayer AI plugin integration'
EMBED_END = '# END LimbusLyric SPlayer AI plugin integration'

EMBEDDED_CODE = r'''
_SPLAYER_AI_PLUGIN_ID = 'limbus.ai.assistant'
_SPLAYER_AI_PLUGIN_FILENAME = 'limbus-ai-assistant.js'
_SPLAYER_AI_PLUGIN_B64 = (
__BASE64_LINES__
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
        if version > 0 and os.path.isfile(script_path):
            return dict(current, reason='newer-installed')
        if version == 0:
            installed = _splayer_ai_read_bytes(script_path)
            if installed is not None and hashlib.sha1(installed).hexdigest() == entry['hash']:
                return current

    old_script = _splayer_ai_read_bytes(script_path)
    manifest['plugins'][plugin_id] = entry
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
'''

ROOT_DISCOVERY = '''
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


'''

AI_LYRIC_PUSH = '''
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
            previous_revision = self._lyric_revision
            try:
                result = self.ingest_pushed_lyrics(payload)
            except Exception as exc:
                log('SPlayer AI歌词入库失败', exc=exc)
                raise _SPlayerRequestError(422, 'lyric-ingest-failed') from exc
            if not isinstance(result, dict) or result.get('ok') is not True:
                raise _SPlayerRequestError(422, 'lyric-ingest-failed')
            # The regular ingest signature can coincide for translations of equal length.
            if self._lyric_revision == previous_revision:
                self._lyric_revision += 1
            return dict(result, revision=self._lyric_revision)

'''

PAIR_OLD = '''            if self._pairing is None or self._pairing[:2] != (client, origin):
                self._pairing = (client, origin, secrets.token_urlsafe(32))
                self._track_event = None
                self._lyric_event = None
            return self._pairing[2]

    def authorized(self, client, origin, token):
        with self._lock:
            return bool(self._httpd is not None and self._pairing is not None
                        and (client, origin) == self._pairing[:2]
                        and token.isascii() and hmac.compare_digest(token, self._pairing[2]))
'''
PAIR_NEW = '''            key = (client, origin)
            token = self._pairings.pop(key, None)
            if token is None:
                token = secrets.token_urlsafe(32)
            self._pairings[key] = token
            if len(self._pairings) > 4:
                del self._pairings[next(iter(self._pairings))]
            return token

    def authorized(self, client, origin, token):
        with self._lock:
            key = (client, origin)
            stored = self._pairings.get(key)
            if (self._httpd is None or stored is None or not isinstance(token, str)
                    or not token.isascii() or not hmac.compare_digest(token, stored)):
                return False
            self._pairings[key] = self._pairings.pop(key)
            return True
'''

PAIR_SESSIONS = '''    def pair(self, client, origin, token=''):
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
'''

OVERLAY_HELPER = '''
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

'''

SESSION_READ = '''            track_event = endpoint._track_event
            lyric_event = endpoint._lyric_event
            if event == 'trackChange':
                if track_event and (sequence < track_event[0] or
                                    (sequence == track_event[0] and key != track_event[1])):
                    raise _SPlayerRequestError(409, 'stale-event')
'''
SESSION_READ_NEW = '''            pairing_key = (client, origin)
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
'''

POST_OLD = '''                payload = self._read_json_body(262144 if path == '/push-lyrics' else 65536)
                result = bridge._apply_plugin_event(endpoint, client, origin, token,
                                                    payload, push=path == '/push-lyrics')
'''
POST_NEW = '''                payload = self._read_json_body(65536 if path == '/notify' else 262144)
                if path == '/push-ai-lyrics':
                    result = bridge._apply_ai_lyric_push(endpoint, client, origin, token, payload)
                else:
                    result = bridge._apply_plugin_event(endpoint, client, origin, token,
                                                        payload, push=path == '/push-lyrics')
'''

BUILTIN_ANCHOR = """_SPLAYER_BUILTIN_PLUGIN_B64 = base64.b64encode(
    _SPLAYER_BUILTIN_PLUGIN_SOURCE.encode('utf-8')).decode('ascii')
"""
AUTO_START_ANCHOR = '''    """Enable + start the direct bridge when SPlayer-Next is chosen in the combo."""
'''
SELECT_ANCHOR = "    started = _splayer_auto_start_bridge(panel)\n"
ONLINE_ANCHOR = '''        if first:
            self._online_logged = True

    def _apply_now_playing(self, payload, generation=None):
'''
ONLINE_NEW = '''        if first:
            self._online_logged = True
            if self._cfg_override is None:
                _splayer_trigger_ai_plugin_autoinstall(reason='online')

    def _apply_now_playing(self, payload, generation=None):
'''

UI_REFRESH_ANCHOR = '''            label.setText(short_text)
            label.setToolTip(tip)
'''
UI_REFRESH_NEW = r'''            ai_message = _splayer_ai_install_message(_SPLAYER_AI_INSTALL['result'])
            if ai_message:
                tip += '\n' + ai_message
            label.setText(short_text)
            label.setToolTip(tip)
'''
UI_TOGGLE_ANCHOR = '''        if enabled:
            _splayer_bridge(auto_start=True)
        else:
            _splayer_stop()
        _refresh_status()
'''
UI_TOGGLE_NEW = '''        if enabled:
            _splayer_trigger_ai_plugin_autoinstall(reason='direct-enabled')
            _splayer_bridge(auto_start=True)
        else:
            _splayer_stop()
        _refresh_status()
'''
UI_EXPORT_ANCHOR = '''    def _export_plugin_clicked(*_args):
        result = splayer_export_builtin_plugin()
'''
UI_EXPORT_NEW = r'''    def _export_plugin_clicked(*_args):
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
'''
UI_DIALOG_ANCHOR = r"""                    '3. 选择上述 limbus-lyric-bridge.js 并启用即可。' % written)
"""
UI_DIALOG_NEW = r"""                    '3. 选择上述 limbus-lyric-bridge.js 并启用即可。\n\n%s'
                    % (written, ai_message))
"""

REVIEW_STORE = r'''
_SPLAYER_AI_REVIEWS = {
    'lock': threading.RLock(), 'path': None, 'rows': None,
    'revision': 0, 'pending_popup_id': None,
}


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


def _splayer_ai_review_rows():
    """Read or reuse the history with the review lock held."""
    state = _SPLAYER_AI_REVIEWS
    path = splayer_ai_reviews_path()
    if state['rows'] is not None and state['path'] == path:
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
                continue
            record_id = _splayer_ai_review_text(row.get('id'), 128)
            if not record_id or record_id in ids:
                continue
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
        log('读取AI乐评历史失败', exc=exc)
    rows.sort(key=lambda row: row['updated_at'], reverse=True)
    if state['path'] is not None and state['path'] != path:
        state['revision'] += 1
    state.update(path=path, rows=rows[:500], pending_popup_id=None)
    return state['rows']


def splayer_ai_reviews_list(query=''):
    term = str(query or '').strip().casefold()
    with _SPLAYER_AI_REVIEWS['lock']:
        return [dict(row) for row in _splayer_ai_review_rows()
                if not term or any(term in row[key].casefold() for key in ('title', 'artist', 'album', 'review'))]


def _splayer_ai_review_commit(rows, popup_id=None):
    """Publish an update only after the atomic disk write has succeeded."""
    state = _SPLAYER_AI_REVIEWS
    try:
        _write_json_atomic(state['path'], rows)
    except Exception as exc:
        log('写入AI乐评历史失败', exc=exc)
        return {'ok': False, 'reason': 'review-storage-failed'}
    pending_id = popup_id or state['pending_popup_id']
    state.update(rows=rows, revision=state['revision'] + 1,
                 pending_popup_id=pending_id if any(row['id'] == pending_id for row in rows) else None)
    return {'ok': True, 'revision': state['revision'], 'count': len(rows)}


def splayer_ai_review_add(payload):
    if not _splayer_ai_review_content_is_valid(payload):
        return {'ok': False, 'reason': 'invalid-review-payload'}
    track_key = _splayer_ai_review_text(payload.get('trackKey'), 2048)
    title = payload['title'].strip()
    artist = _splayer_ai_review_text(payload.get('artist'), 512)
    with _SPLAYER_AI_REVIEWS['lock']:
        rows = _splayer_ai_review_rows()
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
        result = _splayer_ai_review_commit(top[:500], record['id'] if payload.get('autoShow', True) is True else None)
        if result['ok']:
            result['record'] = dict(record)
        return result


def splayer_ai_review_delete(review_id):
    with _SPLAYER_AI_REVIEWS['lock']:
        rows = _splayer_ai_review_rows()
        retained = [row for row in rows if row['id'] != review_id]
        if len(retained) == len(rows):
            return {'ok': False, 'reason': 'review-not-found'}
        return _splayer_ai_review_commit(retained)


def splayer_ai_reviews_clear():
    with _SPLAYER_AI_REVIEWS['lock']:
        _splayer_ai_review_rows()
        return _splayer_ai_review_commit([])


'''

REVIEW_PUSH = '''    def _apply_ai_review_push(self, endpoint, client, origin, token, payload):
        if not _splayer_ai_review_content_is_valid(payload):
            raise _SPlayerRequestError(400, 'invalid-review-payload')
        with self._lock, endpoint._lock:
            if self._lifecycle != 'running' or self._status_server is not endpoint:
                raise _SPlayerRequestError(503, 'bridge-unavailable')
            if not endpoint.authorized(client, origin, token):
                raise _SPlayerRequestError(401, 'invalid-pairing')
            endpoint._pairings[(client, origin)]['authenticated'] = True
        # History writes can be slow. Once accepted, commit outside the playback locks.
        result = splayer_ai_review_add(payload)
        if not result['ok']:
            raise _SPlayerRequestError(500, 'review-storage-failed')
        return {'ok': True, 'id': result['record']['id'], 'revision': result['revision'], 'count': result['count']}

'''

REVIEW_UI = r'''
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
            self.controller = controller
            self.rows = {}
            self.selected = None
            self.setObjectName('splayerAiReviewWindow')
            self.setWindowTitle('AI 乐评')
            self.setMinimumSize(700, 460)
            self.setStyleSheet("""
                QWidget#splayerAiReviewWindow { background: #15181e; }
                QFrame#historyCard, QFrame#readingCard { background: #1e222b; border-radius: 12px; }
                QLabel, QCheckBox { color: #eef1f6; }
                QLabel#reviewTitle { font-size: 26px; font-weight: 700; }
                QLabel#reviewMeta, QLabel#reviewCount { color: #b1bfce; }
                QLineEdit, QListWidget, QTextBrowser {
                    background: #181c24; color: #eef1f6; border: 1px solid #343d4b;
                    border-radius: 7px; padding: 8px; selection-background-color: #3f5773;
                }
                QListWidget::item { padding: 8px 6px; border-radius: 5px; }
                QListWidget::item:selected { background: #345270; color: #f3f8ff; }
                QPushButton { background: #323c4b; color: #eef1f6; border: 1px solid #41536a;
                              border-radius: 6px; padding: 6px 10px; }
                QPushButton:hover { background: #405772; }
                QPushButton:disabled { background: #252b35; color: #8993a2; }
                QScrollBar:vertical { background: #181c24; width: 10px; margin: 0; }
                QScrollBar::handle:vertical { background: #566a82; border-radius: 4px; min-height: 24px; }
                QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
                QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
                QSplitter::handle { background: #15181e; }
            """)
            layout = Widgets.QVBoxLayout(self)
            layout.setContentsMargins(14, 14, 14, 14)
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
            layout.addLayout(toolbar)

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

            self.geometry_timer = Core.QTimer(self)
            self.geometry_timer.setSingleShot(True)
            self.geometry_timer.setInterval(300)
            self.geometry_timer.timeout.connect(self.save_geometry)
            saved = cfg['geometry']
            if saved:
                x, y, width, height = saved
                area = screen_area(Core.QPoint(x, y))
                self.resize(max(700, min(width, area.width())), max(460, min(height, area.height())))
                self.move(fit_point(x, y, self.width(), self.height(), area))
            else:
                self.resize(920, 620)
                area = screen_area()
                self.move(fit_point(area.center().x() - self.width() // 2, area.center().y() - self.height() // 2,
                                    self.width(), self.height(), area))
            self._display(None)

        def _set_on_top(self, checked):
            visible = self.isVisible()
            self.setWindowFlag(Qt.WindowStaysOnTopHint, checked)
            if visible:
                self.setAttribute(Qt.WA_ShowWithoutActivating, False)
                self.show()
                self.raise_()
            self.controller.save(always_on_top=checked)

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
            self.body.setHtml(''.join('<p style="margin-bottom:12px;">' +
                                      html.escape(paragraph).replace('\n', '<br>') + '</p>'
                                      for paragraph in paragraphs))
            cursor = Gui.QTextCursor(self.body.document())
            cursor.select(Gui.QTextCursor.Document)
            spacing = Gui.QTextBlockFormat()
            spacing.setLineHeight(165, Gui.QTextBlockFormat.ProportionalHeight)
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
            self.clear_button.setEnabled(bool(total))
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
            self.save_geometry()
            event.ignore()
            self.hide()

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

        def set_count(self, count):
            self.label.setText('♪ AI 乐评' + (' · %d' % count if count else ''))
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
        panel.destroyed.connect(self.dispose)

    def save(self, **changes):
        changes = {key: value for key, value in changes.items() if self.cfg.get(key) != value}
        if changes:
            self.cfg.update(changes)
            try:
                save_ext_settings({'splayer_ai_review': changes})
            except Exception as exc:
                log('保存AI乐评窗口设置失败', exc=exc)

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
        state = _SPLAYER_AI_REVIEWS
        with state['lock']:
            self.count = len(_splayer_ai_review_rows())
            revision = state['revision']
            if revision == self.revision:
                return
            popup = state['pending_popup_id']
            state['pending_popup_id'] = None
            self.revision = revision
        self.button.setText('AI乐评(%d)' % self.count if self.count else 'AI乐评')
        self.sync_badge()
        if popup and splayer_ai_review_cfg()['auto_popup']:
            self.present(popup, activate=False)
        elif self.window is not None:
            self.window.refresh()

    def present(self, review_id=None, activate=True):
        if self.window is None:
            self.window = self.window_type(self)
        self.window.present_review(review_id, activate=activate)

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
        if self.window is not None and self.window.isVisible():
            self.window.save_geometry()
        for widget in (self.window, self.badge):
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self.window = self.badge = None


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


'''


AI_LYRIC_STORE = r'''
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
    # Protect other indexed tracks with the same display title or native ID.
    if any(row is not previous and os.path.normcase(row['path']) == os.path.normcase(path) for row in rows):
        directory, name = os.path.split(path)
        identity = json.dumps([record['track'].get('source'), record['track_key']])
        marker = hashlib.sha256(identity.encode('utf-8')).hexdigest()[:12]
        path = os.path.join(directory, marker + '.' + name)
        if any(row is not previous and os.path.normcase(row['path']) == os.path.normcase(path) for row in rows):
            return {'ok': False, 'reason': 'lyric-path-conflict'}
    try:
        path = _splayer_managed_ai_lyric_path(path, status)
    except ValueError:
        return {'ok': False, 'reason': 'unsafe-lyric-file'}
    try:
        on_disk = _splayer_ai_lyric_file_hash(path)
    except FileNotFoundError:
        on_disk = None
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
            _write_text_atomic(path, ttml)
            written = True
        record = dict(record, path=path, mode=mode, hash=digest, updated_at=int(time.time() * 1000))
        revision = _splayer_commit_ai_lyric(([record] + [row for row in rows if row is not previous])[:300])
    except Exception:
        if written:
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
            return _splayer_write_ai_lyric(saved, previous, record, ttml, overwrite, before_commit=before_commit)
        except (OSError, ValueError) as exc:
            log('写入AI双语TTML失败', exc=exc)
            return {'ok': False, 'reason': 'lyric-write-failed'}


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


'''

AI_LYRIC_SAVE_ROUTE = '''    def _apply_ai_lyric_save(self, endpoint, client, origin, token, payload):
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
        if payload.get('automatic') is True and not _splayer_ai_lyric_auto_save_enabled():
            return {'ok': False, 'reason': 'auto-save-disabled'}
        result = splayer_save_ai_lyric_to_player(payload)
        if not result['ok']:
            reason = result['reason']
            raise _SPlayerRequestError(400 if reason == 'invalid-lyric-payload' else 500, reason)
        return result

'''

AI_COMMAND_METHODS = '''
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
                command['expires_at'] = now + (120 if command['action'] == 'generate_review' else 240)
            if ((previous == 'claimed' and phase in ('running', 'error'))
                    or (previous == 'running' and phase in ('running', 'error', 'done'))
                    or (previous == 'done' and phase == 'done')):
                command.update(status=phase, ok=payload['ok'], message=message or command['message'],
                               trackTitle=title or command['trackTitle'])
                self._ai_command_revision += 1
                return {'ok': True, 'accepted': True, 'remainingMs': self._ai_command_remaining(command, now)}
            return {'ok': True, 'accepted': False}

'''

AI_COMMAND_API = '''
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


'''

WORKBENCH_BACKGROUND = r'''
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


'''

AI_LYRIC_TAB = r'''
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
            auto.toggled.connect(self.set_auto_save)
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
                log('保存AI歌词自动回传设置失败', exc=exc)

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


'''


WORKBENCH_WINDOW = r'''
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
            if os.name == 'nt' and Widgets.QApplication.platformName().lower() == 'windows':
                try:
                    import ctypes
                    value = ctypes.c_int(1)
                    set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
                    handle = ctypes.c_void_p(int(self.winId()))
                    for attribute in (20, 19):
                        if set_attribute(handle, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                            break
                except Exception:
                    pass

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

'''


def _replace_once(source, before, after, label):
    patched_count = source.count(after)
    if patched_count == 1:
        return source
    if patched_count or source.count(before) != 1:
        raise ValueError(f'{label}: expected one integration anchor')
    return source.replace(before, after, 1)


def _embed_plugin(source, plugin_bytes):
    encoded = base64.b64encode(plugin_bytes).decode('ascii')
    literals = '\n'.join("    '%s'" % line for line in textwrap.wrap(encoded, width=96))
    block = EMBED_START + '\n' + EMBEDDED_CODE.strip().replace('__BASE64_LINES__', literals) + '\n' + EMBED_END
    if EMBED_START in source or EMBED_END in source:
        if source.count(EMBED_START) != 1 or source.count(EMBED_END) != 1:
            raise ValueError('Embedded plugin: expected exactly one complete integration block')
        start = source.index(EMBED_START)
        end = source.index(EMBED_END) + len(EMBED_END)
        if end <= start:
            raise ValueError('Embedded plugin: invalid integration block order')
        return source[:start] + block + source[end:]
    return _replace_once(source, BUILTIN_ANCHOR, BUILTIN_ANCHOR + '\n\n' + block + '\n',
                         'Built-in plugin')


WORKBENCH_MARKER = '# LimbusLyric AI workbench integration v1.4'
WORKBENCH_RELIABILITY_MARKER = '# LimbusLyric AI workbench reliability integration'
AI_RELAY_MARKER = '# LimbusLyric AI relay integration v1.5'
AI_RELAY_RELIABILITY_MARKER = '# LimbusLyric AI relay reliability integration'
AI_RELAY_COMPAT_MARKER = '# LimbusLyric AI relay transport compatibility'

AI_RELAY = r'''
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


'''

SPLAYER_TOPMOST_WIN32 = '''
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


'''

SPLAYER_TOPMOST_CONTROLLER = '''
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

'''

SPLAYER_ZERO_TOUCH = '''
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
        if not selected(panel):
            return original_warmup(panel)
        try:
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

    original_stop = getattr(panel_cls, 'stop', None)
    if callable(original_stop):
        @functools.wraps(original_stop)
        def stop(panel, *args, **kwargs):
            # The host clears all arming flags on Stop, so remember the user's
            # intent separately from the flags of a panel that just launched.
            result = original_stop(panel, *args, **kwargs)
            panel._ext_splayer_zero_touch_stopped = True
            return result

        panel_cls.stop = stop
    panel_cls._arm_zero_touch_selected_player = arm
    panel_cls._warmup_selected_player = warmup
    panel_cls._ext_splayer_zero_touch_patched = True
    return True


'''


def _integrate_splayer_zero_touch(source):
    register = 'def _register_splayer_player_spec(module_globals):\n'
    install_player = '''            registered = _register_splayer_player_spec(module_globals)
            patched = _patch_splayer_source_match(module_globals)
            _STATE['splayer_player_option'] = bool(registered or patched)
'''
    ready_state = '''    state = state if isinstance(state, dict) else {}
    title = str(state.get('title') or '').strip()
    artist = str(state.get('artist') or '').strip()
    label = 'track=%s | rev=%d' % (str(track_id or '-')[:48], int(revision or 0))
'''
    source = _replace_once(source, register, SPLAYER_ZERO_TOUCH.lstrip('\n') + register, 'SPlayer zero-touch hooks')
    source = _replace_once(source, install_player, '''            registered = _register_splayer_player_spec(module_globals)
            patched = _patch_splayer_source_match(module_globals)
            zero_touch = _patch_splayer_zero_touch(module_globals)
            _STATE['splayer_player_option'] = bool(registered or patched or zero_touch)
''', 'Install the SPlayer zero-touch hooks')
    return _replace_once(source, ready_state, '''    if getattr(panel, '_is_started', None) is False or getattr(panel, '_auto_armed', None) is False:
        return False
    checked = getattr(getattr(panel, 'auto_track_check', None), 'isChecked', None)
    if callable(checked) and not checked():
        return False
''' + ready_state, 'Respect paused automatic lyrics in the ready callback')


def _integrate_splayer_topmost(source):
    types_anchor = '_SPlayerAiReviewWindow = None\n'
    # Older builds already contain the UI hooks. Upgrade their two embedded
    # sections before the exact-match installer checks for duplicate anchors.
    if '_SPLAYER_TOPMOST_FLAGS = ' in source and '_SPLAYER_TOPMOST_COOLDOWN = {}' not in source:
        source = _workbench_section(source, '_SPLAYER_TOPMOST_FLAGS = ', types_anchor,
                                    SPLAYER_TOPMOST_WIN32.lstrip('\n'))
        source = _workbench_section(source, '    def _connect_topmost(self, panel):\n',
                                    '    def save(self, **changes):\n',
                                    SPLAYER_TOPMOST_CONTROLLER.lstrip('\n') + '\n')
    controller_connect = '        panel.destroyed.connect(self.dispose)\n'
    refresh = "    def refresh(self):\n        page = getattr(self.window, 'ai_lyrics_tab', None)\n"
    dispose = '    def dispose(self, *_args):\n'
    badge = '        def set_count(self, count):\n'
    startup = "            _STATE['splayer_player_option'] = bool(registered or patched or zero_touch)\n"
    toggle_before = '''        def _set_on_top(self, checked):
            visible = self.isVisible()
            self.setWindowFlag(Qt.WindowStaysOnTopHint, checked)
            if visible:
                self.setAttribute(Qt.WA_ShowWithoutActivating, False)
                self.show()
                self.raise_()
            self.controller.save(always_on_top=checked)
'''
    review_show = '''        def showEvent(self, event):
            super().showEvent(event)
            if os.name == 'nt' and Widgets.QApplication.platformName().lower() == 'windows':
                try:
                    import ctypes
                    value = ctypes.c_int(1)
                    set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
                    handle = ctypes.c_void_p(int(self.winId()))
                    for attribute in (20, 19):
                        if set_attribute(handle, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                            break
                except Exception:
                    pass
'''
    timer = '        timer.setInterval(700)\n        timer.timeout.connect(_safe_slot(_refresh_status))\n'
    edits = [
        (types_anchor, SPLAYER_TOPMOST_WIN32.lstrip('\n') + types_anchor, 'Private Win32 topmost API'),
        (startup, startup + '            _patch_splayer_h85_topmost(module_globals)\n', 'Guard legacy H85 promotion'),
        (controller_connect, '        self._connect_topmost(panel)\n' + controller_connect
         + '\n' + SPLAYER_TOPMOST_CONTROLLER.lstrip('\n'), 'Connect unified topmost state'),
        (refresh, refresh.replace('        page', '        self._refresh_topmost()\n        page'),
         'Check stacking independently of history changes'),
        (dispose, dispose + '        self._disconnect_topmost()\n', 'Release topmost controller references'),
        (badge, '''        def showEvent(self, event):
            super().showEvent(event)
            self.controller.schedule_topmost()

''' + badge, 'Check the badge after it shows'),
        (review_show, '''        def showEvent(self, event):
            super().showEvent(event)
            _splayer_ai_dark_title_bar(self)
            if self.controller.cfg['always_on_top']:
                self.controller.schedule_topmost()
''', 'Check the review window after it shows'),
        (toggle_before, '''        def _set_on_top(self, checked):
            visible = self.isVisible()
            self.controller.save(always_on_top=checked)
            self.setWindowFlag(Qt.WindowStaysOnTopHint, checked)
            if visible:
                self.setAttribute(Qt.WA_ShowWithoutActivating, True)
                self.show()
            if checked:
                self.controller.schedule_topmost()
''', 'Switch review topmost without requesting focus'),
        (timer, timer.replace('setInterval(700)', 'setInterval(600)'), 'Refresh window stacking every 600 ms'),
    ]
    for before, after, label in edits:
        source = _replace_once(source, before, after, label)
    register = '            registered = _register_splayer_player_spec(module_globals)\n'
    return _replace_once(source, register, '''            try:
                _install_splayer_uia_guard(module_globals)
            except Exception as exc:
                log('SPlayer直连UIA保护安装失败', exc=exc)
''' + register, 'Avoid redundant accessibility probes during SPlayer direct sync')


def _workbench_section(source, start_anchor, end_anchor, replacement):
    if source.count(start_anchor) != 1 or source.count(end_anchor) != 1:
        raise ValueError('AI workbench update: missing unique section anchors')
    start = source.index(start_anchor)
    end = source.index(end_anchor, start)
    return source[:start] + replacement + source[end:]


def _integrate_splayer_ai_relay(source):
    handler = 'def _make_splayer_status_handler(endpoint):\n'
    if AI_RELAY_COMPAT_MARKER in source:
        return source.replace("_splayer_relay_ip.ip_network('fc00::/18'))",
                              "_splayer_relay_ip.ip_network('fc00::/18'),\n"
                              "                            _splayer_relay_ip.ip_network('2001:2::/48'))", 1)
    relay_source = '\n'.join((AI_RELAY_MARKER, AI_RELAY_RELIABILITY_MARKER, AI_RELAY_COMPAT_MARKER,
                              AI_RELAY.lstrip('\n')))
    if AI_RELAY_MARKER in source:
        already_reliable = AI_RELAY_RELIABILITY_MARKER in source
        source = _workbench_section(source, AI_RELAY_MARKER + '\n', handler, relay_source)
        if already_reliable:
            return source
        return _replace_once(source,
                             "                    self._write_json(200, endpoint._ai_relay.cancel(payload.get('id'), origin, job_token))\n",
                             "                    self._write_json(200, endpoint._ai_relay.cancel(\n"
                             "                        payload.get('id'), origin, job_token, ack=payload.get('ack') is True))\n",
                             'Upgrade AI relay acknowledgement')
    allowed = "    'content-type', 'x-limbus-bridge', 'x-limbus-client', 'x-limbus-token',\n"
    cors = "                methods.update({'/ai-command/poll': 'GET', '/ai-command/result': 'POST'})\n"
    get_paths = "                if path not in ('/pair', '/status', '/ai-command/poll'):\n"
    poll = "                if path == '/ai-command/poll':\n"
    post_paths = "                                '/ai-command/result'):\n"
    post_limit = "                limit = 16384 if path == '/ai-command/result' else (65536 if path == '/notify' else 262144)\n"
    post_payload = "                payload = self._read_json_body(limit)\n                if path == '/ai-command/result':\n"
    command_init = '        self._ai_command_waiters = set()\n'
    server_start = '            self._httpd = httpd\n            self._thread = thread\n            try:\n                thread.start()\n'
    server_failed = '                self._httpd = None\n                self._thread = None\n                self._last_error = '
    listening = "endpoints=/ping,/status,/notify,/push-lyrics,/push-ai-lyrics,/push-ai-review,/save-ai-lyric,/ai-command/poll,/ai-command/result"
    stop = '            self._ai_command_changed.notify_all()\n        if httpd is not None:\n'
    deadline = "                command['expires_at'] = now + (120 if command['action'] == 'generate_review' else 240)\n"
    edits = [
        (handler, relay_source + handler, 'Install the bounded AI relay'),
        (allowed, allowed + "    'x-limbus-relay-token',\n", 'Allow the relay credential header in preflight'),
        (cors, cors + "                methods.update({'/ai-relay/start': 'POST', '/ai-relay/poll': 'GET',\n"
         "                                '/ai-relay/cancel': 'POST'})\n", 'Preflight AI relay routes'),
        (get_paths, get_paths.replace("'/ai-command/poll'", "'/ai-command/poll', '/ai-relay/poll'"), 'AI relay poll route'),
        (poll, '''                if path == '/ai-relay/poll':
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
''' + poll, 'Authenticated AI relay long poll'),
        (post_paths, post_paths.replace("'/ai-command/result'", "'/ai-command/result', '/ai-relay/start', '/ai-relay/cancel'"),
         'AI relay start and cancel routes'),
        (post_limit, """                limit = {'/ai-command/result': 16384, '/notify': 65536,
                         '/ai-relay/start': 524288, '/ai-relay/cancel': 4096}.get(path, 262144)
""", 'Bound relay request bodies'),
        (post_payload, '''                payload = self._read_json_body(limit)
                if path == '/ai-relay/start':
                    self._write_json(200, endpoint._ai_relay.start(origin, payload))
                    return
                if path == '/ai-relay/cancel':
                    job_token = self._single_header('X-Limbus-Relay-Token')
                    self._write_json(200, endpoint._ai_relay.cancel(
                        payload.get('id'), origin, job_token, ack=payload.get('ack') is True))
                    return
                if path == '/ai-command/result':
''', 'Authenticated AI relay start and cancel'),
        (command_init, command_init + '        self._ai_relay = _SPlayerAiRelay()\n', 'Initialize per-endpoint relay state'),
        (server_start, server_start.replace('            try:\n', '            self._ai_relay.open()\n            try:\n'),
         'Open relay before serving requests'),
        (server_failed, server_failed.replace('                self._last_error', '                self._ai_relay.close()\n'
                                              '                self._last_error'), 'Close relay when startup fails'),
        (listening, listening + ',/ai-relay/start,/ai-relay/poll,/ai-relay/cancel', 'Log the relay routes'),
        (stop, stop.replace('        if httpd', '            self._ai_relay.close()\n        if httpd'),
         'Cancel work and wake relay long polls on stop'),
        (deadline, '''                seconds = payload.get('timeoutSec')
                seconds = seconds if type(seconds) is int and 15 <= seconds <= 600 else 60
                duration = (max(120.0, seconds + 30.0) if command['action'] == 'generate_review'
                            else max(240.0, min(1800.0, seconds * 3.0 + 60.0)))
                command['expires_at'] = now + duration
''', 'Derive command deadlines from the model timeout'),
    ]
    for before, after, label in edits:
        source = _replace_once(source, before, after, label)
    return source


def _upgrade_workbench_reliability(source):
    source = _workbench_section(source, '    def _expire_ai_command(self, now):\n',
                                "    def pair(self, client, origin, token=''):\n", AI_COMMAND_METHODS.lstrip('\n'))
    source = _workbench_section(source, 'def _splayer_ai_command_context():\n', 'def splayer_ai_reviews_path():\n',
                                AI_COMMAND_API.lstrip('\n') + WORKBENCH_BACKGROUND.lstrip('\n'))
    source = _workbench_section(source, '        def _setup_workbench(self, layout):\n',
                                '        def _set_on_top(self, checked):\n', WORKBENCH_WINDOW.lstrip('\n'))
    source = _workbench_section(source, '_SPLAYER_AI_LYRICS = {', 'def _install_splayer_direct_ui(panel):\n',
                                AI_LYRIC_STORE.lstrip('\n') + AI_LYRIC_TAB.lstrip('\n'))
    review_read = '''    with _SPLAYER_AI_REVIEWS['lock']:
        rows = _splayer_ai_review_rows(reread=True)
        if rows is None:
            return {'ok': False, 'reason': 'review-store-corrupt'}
        if track_key:
'''
    review_commit = "        result = _splayer_ai_review_commit(top[:500], record['id'] if payload.get('autoShow', True) is True else None)\n"
    review_route = '''        result = splayer_ai_review_add(payload)
        if not result['ok']:
            raise _SPlayerRequestError(500, result['reason'])
        record = result['record']
        endpoint.complete_ai_command_push(payload.get('requestId'), 'generate_review', client, origin, token,
'''
    lyric_route = '''        result = splayer_save_ai_lyric_to_player(payload)
        if not result['ok']:
            reason = result['reason']
            raise _SPlayerRequestError(400 if reason == 'invalid-lyric-payload' else 500, reason)
        record = result['record']
        message = '已写入播放器歌词库' if result['mode'] == 'repo' else '已保存至暂存目录'
        endpoint.complete_ai_command_push(payload.get('requestId'), 'translate_lyric', client, origin, token,
'''
    edits = [
        ('''            bar, self.review_command_controls = _splayer_workbench_action_bar(q, '✨ 实时生成当前歌曲乐评')
            self.review_command_controls[0].clicked.connect(lambda: self._request_command('generate_review'))
            layout.addLayout(bar)
''', '''            control_card = Widgets.QFrame()
            control_card.setObjectName('workbenchControls')
            controls = Widgets.QVBoxLayout(control_card)
            controls.setContentsMargins(10, 8, 10, 8)
            controls.setSpacing(5)
            bar, self.review_command_controls = _splayer_workbench_action_bar(q, '立即生成当前歌曲乐评')
            self.review_command_controls[0].clicked.connect(lambda: self._request_command('generate_review'))
            controls.addLayout(bar)
''', 'Put review actions in a glass control card'),
        ('''                toolbar.addWidget(button)
            layout.addLayout(toolbar)

            splitter = Widgets.QSplitter(Qt.Horizontal)
''', '''                toolbar.addWidget(button)
            controls.addLayout(toolbar)
            layout.addWidget(control_card)

            splitter = Widgets.QSplitter(Qt.Horizontal)
''', 'Put review preferences in the same control card'),
        ("            self.label.setText('♪ AI 乐评' +", "            self.label.setText('AI 乐评' +",
         'Use a text-only desktop badge'),
        ('def splayer_ai_review_add(payload):\n', 'def splayer_ai_review_add(payload, *, before_commit=None):\n',
         'Review commit guard'),
        (review_read, '''    producer, sequence = payload.get('reviewProducer'), payload.get('reviewSequence')
    versioned = producer is not None or sequence is not None
    if versioned and (not track_key or not isinstance(producer, str) or not re.fullmatch(r'[a-f0-9]{32}', producer)
                      or type(sequence) is not int or not 0 < sequence <= 2**53 - 1):
        return {'ok': False, 'reason': 'invalid-review-payload'}
''' + review_read.replace('        if track_key:\n', '''        order = _SPLAYER_AI_REVIEWS.setdefault('order', {})
        order_key = (_SPLAYER_AI_REVIEWS['path'], track_key, producer)
        if versioned and sequence < order.get(order_key, 0):
            return {'ok': False, 'reason': 'stale-ai-review'}
        if track_key:
'''), 'Reject earlier review generations in the history lock'),
        (review_commit, '''        if before_commit is not None:
            before_commit()
''' + review_commit + '''        if result['ok'] and versioned:
            order.pop(order_key, None)
            order[order_key] = sequence
            if len(order) > 500:
                del order[next(iter(order))]
''', 'Check the command and publish the review watermark on commit'),
        ("            endpoint.check_ai_command_push(payload.get('requestId'), 'generate_review', client, origin)\n",
         "            endpoint.check_ai_command_push(payload, 'generate_review', client, origin, token)\n",
         'Authenticate review claim'),
        ("            endpoint.check_ai_command_push(payload.get('requestId'), 'translate_lyric', client, origin)\n",
         "            endpoint.check_ai_command_push(payload, 'translate_lyric', client, origin, token)\n",
         'Authenticate lyric claim'),
        (review_route, '''        def check_commit():
            endpoint.check_ai_command_push(payload, 'generate_review', client, origin, token)

        result = splayer_ai_review_add(payload, before_commit=check_commit)
        if not result['ok']:
            reason = result['reason']
            status = {'invalid-review-payload': 400, 'stale-ai-review': 409}.get(reason, 500)
            raise _SPlayerRequestError(status, reason)
        record = result['record']
        endpoint.complete_ai_command_push(payload, 'generate_review', origin,
''', 'Revalidate review requests in the history commit'),
        (lyric_route, '''        def check_commit():
            endpoint.check_ai_command_push(payload, 'translate_lyric', client, origin, token)

        result = splayer_save_ai_lyric_to_player(payload, before_commit=check_commit)
        if not result['ok']:
            reason = result['reason']
            raise _SPlayerRequestError(400 if reason == 'invalid-lyric-payload' else 500, reason)
        record = result['record']
        message = '已写入播放器歌词库' if result['mode'] == 'repo' else '已保存至暂存目录'
        endpoint.complete_ai_command_push(payload, 'translate_lyric', origin,
''', 'Revalidate lyric requests in the TTML commit'),
    ]
    for before, after, label in edits:
        source = _replace_once(source, before, after, label)
    return source.replace(WORKBENCH_MARKER, WORKBENCH_MARKER + '\n' + WORKBENCH_RELIABILITY_MARKER, 1)


def _integrate_workbench(source):
    pairing_fields = '        self._pairings = {}\n        self._legacy_pairing = None\n'
    stopped = '            self._pairings.clear()\n            self._legacy_pairing = None\n'
    cors = "                methods['/save-ai-lyric'] = 'POST'\n"
    get_paths = "                if path not in ('/pair', '/status'):\n"
    post_paths = ("                if path not in ('/notify', '/push-lyrics', '/push-ai-lyrics', "
                  "'/push-ai-review', '/save-ai-lyric'):\n")
    status_payload = '                payload = _splayer_status_payload(bridge)\n'
    post_body = "                payload = self._read_json_body(65536 if path == '/notify' else 262144)\n"
    listening = 'endpoints=/ping,/status,/notify,/push-lyrics,/push-ai-lyrics,/push-ai-review'
    review_auth = '''            endpoint._pairings[(client, origin)]['authenticated'] = True
        # History writes can be slow.'''
    save_auth = '''            endpoint._pairings[(client, origin)]['authenticated'] = True
        if payload.get('automatic') is True'''
    review_return = "        return {'ok': True, 'id': result['record']['id'], 'revision': result['revision'], 'count': result['count']}\n"
    save_return = '        return result\n\n    def _apply_ai_lyric_push('
    widget_methods = '        def _set_on_top(self, checked):\n'
    frame_start = '            self.setWindowTitle(\'AI 乐评\')\n'
    frame_end = '            toolbar = Widgets.QHBoxLayout()\n            self.on_top = Widgets.QCheckBox'
    first, last = source.index(frame_start), source.index(frame_end, source.index(frame_start))
    source = source[:first] + '''            self.setWindowTitle('AI 乐评')
            desktop_layout = Widgets.QVBoxLayout(self)
            desktop_layout.setContentsMargins(14, 14, 14, 14)
            desktop_layout.setSpacing(10)
            self._setup_workbench(desktop_layout)
            review_page = Widgets.QWidget()
            self.tabs.addWidget(review_page)
            layout = Widgets.QVBoxLayout(review_page)
            layout.setContentsMargins(5, 6, 5, 5)
            bar, self.review_command_controls = _splayer_workbench_action_bar(q, '✨ 实时生成当前歌曲乐评')
            self.review_command_controls[0].clicked.connect(lambda: self._request_command('generate_review'))
            layout.addLayout(bar)
''' + source[last:]
    old_geometry = '''            saved = cfg['geometry']
            if saved:
                x, y, width, height = saved
                area = screen_area(Core.QPoint(x, y))
                self.resize(max(700, min(width, area.width())), max(460, min(height, area.height())))
                self.move(fit_point(x, y, self.width(), self.height(), area))
            else:
                self.resize(920, 620)
                area = screen_area()
                self.move(fit_point(area.center().x() - self.width() // 2, area.center().y() - self.height() // 2,
                                    self.width(), self.height(), area))
'''
    edits = [
        ('def splayer_ai_reviews_path():\n', AI_COMMAND_API.lstrip('\n') + WORKBENCH_BACKGROUND.lstrip('\n')
         + 'def splayer_ai_reviews_path():\n', 'AI workbench helpers'),
        ("    if cfg['geometry'] and min(cfg['geometry'][2:]) <= 0:\n        cfg['geometry'] = None\n",
         "    if cfg['geometry'] and min(cfg['geometry'][2:]) <= 0:\n        cfg['geometry'] = None\n"
         "    cfg.update(_splayer_workbench_bg_settings(raw))\n", 'AI workbench preferences'),
        (pairing_fields, pairing_fields + '''        self._ai_command_changed = threading.Condition(self._lock)
        self._ai_command = None
        self._ai_command_revision = 0
        self._ai_last_plugin_seen = None
        self._ai_command_waiters = set()
''', 'Initialize the AI command slot'),
        (stopped, stopped + '''            self._ai_command = None
            self._ai_command_revision += 1
            self._ai_last_plugin_seen = None
            self._ai_command_changed.notify_all()
''', 'Wake AI command waiters on stop'),
        ('    def pair(self, client, origin, token=\'\'):\n',
         AI_COMMAND_METHODS.lstrip('\n') + '    def pair(self, client, origin, token=\'\'):\n', 'AI command state machine'),
        (cors, cors + "                methods.update({'/ai-command/poll': 'GET', '/ai-command/result': 'POST'})\n",
         'AI command preflight'),
        (get_paths, get_paths.replace("'/status'", "'/status', '/ai-command/poll'"), 'AI command polling route'),
        (status_payload, '''                if path == '/ai-command/poll':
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
''' + status_payload, 'Authenticated AI command polling'),
        (post_paths, post_paths.replace("'/save-ai-lyric')", "'/save-ai-lyric',\n                                '/ai-command/result')"),
         'AI command result route'),
        (post_body, '''                limit = 16384 if path == '/ai-command/result' else (65536 if path == '/notify' else 262144)
                payload = self._read_json_body(limit)
                if path == '/ai-command/result':
                    self._write_json(200, endpoint.report_ai_command(client, origin, token, payload))
                    return
''', 'Authenticated bounded AI command results'),
        (listening, listening + ',/save-ai-lyric,/ai-command/poll,/ai-command/result', 'Log AI command endpoints'),
        (review_auth, review_auth.replace('        # History',
         "            endpoint.check_ai_command_push(payload.get('requestId'), 'generate_review', client, origin)\n"
         '        # History'), 'Bind review pushes to the request owner'),
        (save_auth, save_auth.replace("        if payload.get('automatic')",
         "            endpoint.check_ai_command_push(payload.get('requestId'), 'translate_lyric', client, origin)\n"
         "        if payload.get('automatic')"), 'Bind lyric saves to the request owner'),
        (review_return, '''        record = result['record']
        endpoint.complete_ai_command_push(payload.get('requestId'), 'generate_review', client, origin, token,
                                          record['id'], record['title'], '已生成最新乐评')
''' + review_return, 'Complete requests on saved reviews'),
        (save_return, '''        record = result['record']
        message = '已写入播放器歌词库' if result['mode'] == 'repo' else '已保存至暂存目录'
        endpoint.complete_ai_command_push(payload.get('requestId'), 'translate_lyric', client, origin, token,
                                          record['id'], record['title'], message)
''' + save_return, 'Complete requests on saved lyrics'),
        (old_geometry, '''            saved = cfg['geometry']
            area = screen_area(Core.QPoint(*saved[:2])) if saved else screen_area()
            self.setMinimumSize(min(780, area.width()), min(520, area.height()))
            width, height = saved[2:] if saved else (1040, 700)
            self.resize(min(width, area.width()), min(height, area.height()))
            x, y = saved[:2] if saved else (area.center().x() - self.width() // 2,
                                            area.center().y() - self.height() // 2)
            self.move(fit_point(x, y, self.width(), self.height(), area))
''', 'Fit the workbench to the available screen'),
        ("            self.tabs.addTab(self.ai_lyrics_tab, 'AI 双语歌词（回传播放器）')\n",
         "            self.tabs.addWidget(self.ai_lyrics_tab)\n"
         "            self.ai_lyrics_tab.command_controls[0].clicked.connect(lambda: self._request_command('translate_lyric'))\n",
         'Mount the lyric page and its command button'),
        ('            self.history = Widgets.QListWidget()\n            self.history.currentItemChanged.connect(self._select)\n',
         '            self.history = Widgets.QListWidget()\n'
         '            self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)\n'
         '            self.history.setTextElideMode(Qt.ElideRight)\n'
         '            self.history.currentItemChanged.connect(self._select)\n', 'Elide long review titles'),
        ('            splitter.setSizes([290, 590])\n', '            splitter.setSizes([310, 690])\n',
         'Widen the reading pane'),
        ("            self.body.setHtml(''.join('<p style=\"margin-bottom:12px;\">' +\n",
         "            self.body.setHtml(''.join('<p style=\"line-height:1.78; margin-bottom:12px;\">' +\n",
         'Style escaped review paragraphs'),
        ('            spacing.setLineHeight(165,', '            spacing.setLineHeight(178,', 'Set native Qt line spacing'),
        (widget_methods, WORKBENCH_WINDOW.lstrip('\n') + widget_methods, 'Glass workbench window'),
        ('        def closeEvent(self, event):\n            self.save_geometry()\n            event.accept()\n',
         '        def closeEvent(self, event):\n            self._save_background_levels()\n'
         '            self.save_geometry()\n            event.accept()\n', 'Persist pending sliders when closing'),
        ('        if page is not None:\n            page.refresh()\n        state = _SPLAYER_AI_REVIEWS\n',
         '        if page is not None:\n            page.refresh()\n            self.window.refresh_command()\n'
         '        state = _SPLAYER_AI_REVIEWS\n', 'Refresh the command HUD independently of history'),
        ('            self.window = self.window_type(self)\n        self.window.present_review(review_id, activate=activate)\n',
         '            self.window = self.window_type(self)\n        self.window.present_review(review_id, activate=activate)\n'
         '        if hasattr(self.window, \'ai_lyrics_tab\'):\n            self.window.refresh_command()\n',
         'Initialize the command HUD on first presentation'),
    ]
    for before, after, label in edits:
        source = _replace_once(source, before, after, label)
    return source


EXIT_RENDER_SMOOTHNESS_MARKER = '# limbus-exit-render-smoothness-v1'
EXIT_RENDER_SMOOTHNESS_V2_MARKER = '# limbus-exit-render-smoothness-v2'

EXIT_RENDER_SMOOTHNESS = '''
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
            cfg = char_size_cfg()
            if cfg.get('enabled') and not line_size_cfg().get('enabled'):
                base_pt = max(CHAR_SIZE_MIN_PT, min(CHAR_SIZE_MAX_PT, _as_int(cfg.get('min_pt'), 22)))
                if visual_style is None:
                    visual_style = (window.font, window.text_color, window.glow_color)
                if isinstance(visual_style, tuple) and len(visual_style) == 3:
                    font, text_color, glow_color = visual_style
                    font = QFont(font)
                    font.setPointSize(base_pt)
                    visual_style = (font, text_color, glow_color)
            return schedule_pre(window, visual_style=visual_style, prewarm_only=prewarm_only)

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


'''


def _integrate_exit_render_smoothness(source):
    if EXIT_RENDER_SMOOTHNESS_V2_MARKER in source:
        return source
    install = 'def install(module_globals):\n'
    topmost = '            _patch_splayer_h85_topmost(module_globals)\n'
    block = EXIT_RENDER_SMOOTHNESS_MARKER + '\n' + EXIT_RENDER_SMOOTHNESS_V2_MARKER + '\n' + EXIT_RENDER_SMOOTHNESS.lstrip('\n')
    if EXIT_RENDER_SMOOTHNESS_MARKER in source:
        next_section = SCREEN_GUARD_SPACING_MARKER + '\n' if SCREEN_GUARD_SPACING_MARKER in source else install
        return _workbench_section(source, EXIT_RENDER_SMOOTHNESS_MARKER + '\n', next_section, block)
    source = _replace_once(source, install, block + install, 'Add exit rendering hot patches')
    return _replace_once(source, topmost, topmost + '''            try:
                _patch_exit_render_smoothness(module_globals)
            except Exception as exc:
                log('歌词退场渲染优化安装失败', exc=exc)
''', 'Install exit rendering hot patches')


SCREEN_GUARD_SPACING_MARKER = '# limbus-screen-guard-spacing-v1'
SCREEN_GUARD_SHARED_METRICS_MARKER = '# limbus-screen-guard-shared-glyph-metrics'

SCREEN_GUARD_SPACING = '''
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


def sync_window_to_screen(window, screen=None, metrics=None):
    if window is None or getattr(window, '_ext_screen_syncing', False):
        return {}
    screen = screen if screen is not None else _screen_guard_find_screen(window)
    if screen is None:
        return {}
    window._ext_screen_syncing = True
    try:
        metrics = metrics if metrics is not None else _screen_guard_read_screen(screen)
        geometry = screen.geometry()
        window._screen_object = screen
        window.screen_w, window.screen_h = geometry.width(), geometry.height()
        window._display_refresh_hz = metrics['hz']
        window._ext_screen_metrics = metrics
        window._ext_screen_wrap_key = (metrics['geom'], metrics['insets_px'], metrics['scale_pct'])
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
    left, top, right, bottom = metrics.get('insets_px', (0, 0, 0, 0)) if options.get('avoid_taskbar', True) else (0, 0, 0, 0)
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
    sync_window_to_screen(window, screen, metrics)
    options = dict(enabled=True, avoid_taskbar=True, strict_edge_clamp=True, last_screen=metrics)
    if save:
        save_screen_guard_cfg(**options)
    else:
        _SCREEN_GUARD_RUNTIME['options'] = options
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
                # A hidden QWidget may not have had a QWindow during initialization.
                _screen_guard_bind_screen(window, getattr(window, '_screen_object', None))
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


'''


def _integrate_screen_guard_and_spacing(source):
    if SCREEN_GUARD_SHARED_METRICS_MARKER in source:
        return source
    install = 'def install(module_globals):\n'
    block = SCREEN_GUARD_SPACING_MARKER + '\n' + SCREEN_GUARD_SHARED_METRICS_MARKER + '\n' + SCREEN_GUARD_SPACING.lstrip('\n')
    if SCREEN_GUARD_SPACING_MARKER in source:
        return _workbench_section(source, SCREEN_GUARD_SPACING_MARKER + '\n', install, block)
    source = _replace_once(source, install, block + install, 'Add screen calibration and spacing hooks')
    source = _replace_once(source, "            'climax_fx': merged_climax}\n",
                           "            'climax_fx': merged_climax, 'screen_guard': _screen_guard_options(data.get('screen_guard'))}\n",
                           'Expose screen guard configuration')
    hook = '            try:\n                _patch_exit_render_smoothness(module_globals)\n'
    return _replace_once(source, hook, '''            try:
                _patch_screen_guard_and_spacing(module_globals)
            except Exception as exc:
                log('屏幕校准与字间距优化安装失败', exc=exc)
''' + hook, 'Install screen guard before exit rendering')


LYRIC_PRESENTATION_MARKER = '# limbus-min-line-stay-typography-v1'

LYRIC_PRESENTATION = '''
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
        save_min_line_stay_cfg(enabled=check.isChecked(), min_ms=value.value())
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
        if section == 'char_size':
            save_ext_settings({section: {'enabled': enabled, 'scope': char_size_cfg()['scope']}})
        else:
            save_ext_settings({section: {'enabled': enabled}})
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
        save_ext_settings({'line_size': lines, 'char_size': chars}, typography_tracks=track_update)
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


'''


def _integrate_lyric_presentation(source):
    if LYRIC_PRESENTATION_MARKER in source:
        if '    window._ensure_fade_timer()\n' in source:
            start = 'def _min_stay_fade(window, rows):\n'
            end = 'def _min_stay_disarm(window):\n'
            fade = LYRIC_PRESENTATION[LYRIC_PRESENTATION.index(start):LYRIC_PRESENTATION.index(end)]
            source = _workbench_section(source, start, end, fade)
        return source

    legacy_taskbar = re.search(r'(?m)^# -+\n# taskbar lyric[^\n]*\n', source)
    if legacy_taskbar is not None:
        entry = re.search(r'(?m)^# -+\n# entry point\n', source[legacy_taskbar.end():])
        if entry is None:
            raise ValueError('Cannot locate end of the legacy taskbar lyric section')
        source = source[:legacy_taskbar.start()] + source[legacy_taskbar.end() + entry.start():]
    source = re.sub(r"(?m)^    'taskbar_ui': False,\n", '', source)
    source = re.sub(r"(?m)^    try:\n        _install_taskbar_ui\(panel\)\n"
                    r"    except Exception as exc:\n        log\([^\n]*\)\n", '', source)
    source = source.replace('        try:\n            taskbar_update(self)\n        except Exception:\n            pass\n', '')
    source = re.sub(r"(?m)^    taskbar = data\.get\('taskbar_lyric'\)[^\n]*\n"
                    r"(?s:.*?)" r"(?=^    splayer = )", '', source)
    source = source.replace("'mixed_source': merged_mixed, 'taskbar_lyric': merged_taskbar,",
                            "'mixed_source': merged_mixed,")
    source = source.replace("              or getattr(panel, '_ext_taskbar_check', None)\n", '')
    source = source.replace("              or getattr(panel, '_ext_char_size_btn', None)\n",
                            "              or getattr(panel, '_ext_typography_card', None)\n")
    source = source.replace("        'taskbar' if anchor is getattr(panel, '_ext_taskbar_check', None) else 'char-size/h51',\n",
                            "        anchor.objectName() or type(anchor).__name__,\n")
    source = source.replace('mixed-source and taskbar sections.', 'and mixed-source sections.')

    source = _workbench_section(source, 'def line_size_dialog(panel):\n', 'def _open_line_size(panel):\n',
                                'def line_size_dialog(panel):\n    return typography_hierarchy_dialog(panel, 0)\n\n\n')
    source = _workbench_section(source, 'def char_size_dialog(panel):\n', 'def _open_char_size(panel):\n',
                                'def char_size_dialog(panel):\n    return typography_hierarchy_dialog(panel, 1)\n\n\n')
    source = _workbench_section(source, 'def char_size_summary():\n', 'def char_size_dialog(panel):\n', """def char_size_summary():
    cfg = char_size_cfg()
    if not cfg.get('enabled'):
        return '关闭'
    if cfg.get('scope') == 'absolute':
        lo, hi = _typography_char_range(cfg, 0)
        span = f'绝对范围 · {lo}–{hi} pt'
    else:
        span = f'跟随行字号 · {cfg["delta_pct"]}%'
    return span + ' · ' + dict(CHAR_SIZE_MODES).get(cfg.get('mode'), '均匀随机')


""")
    source = _workbench_section(source, 'def _make_prepare_typography(original):\n', 'def _patch_line_size(g):\n',
                                'def _make_prepare_typography(original):\n    return _typography_prepare(original)\n\n\n')
    source = re.sub(r'(?m)^def _install_(?:line|char)_size_ui\(panel\):\n(?s:.*?)(?=^# -+\n)', '', source)
    source = _replace_once(source, '''    try:
        _install_line_size_ui(panel)
    except Exception as exc:
        log('初始化每行字号按钮失败', exc=exc)
    try:
        _install_char_size_ui(panel)
    except Exception as exc:
        log('初始化每字字号按钮失败', exc=exc)
''', '''    try:
        _install_typography_hierarchy_ui(panel)
    except Exception as exc:
        log('初始化字幕字号层级控件失败', exc=exc)
    try:
        _install_min_line_stay_ui(panel)
    except Exception as exc:
        log('初始化每句最小出场停留控件失败', exc=exc)
''', 'Install the typography and minimum-stay controls')
    source = _replace_once(source, "    merged_char.update({k: v for k, v in char.items() if k in merged_char})\n",
                           """    merged_char.update({k: v for k, v in char.items() if k in merged_char})
    if merged_char.get('scope') not in ('relative', 'absolute') or ('scope' not in char and char.get('enabled') is True):
        merged_char['scope'] = 'absolute' if char.get('enabled') is True else 'relative'
    merged_char['delta_pct'] = max(5, min(80, _as_int(merged_char.get('delta_pct'), 25)))
""", 'Keep existing absolute character sizes and default new profiles to relative sizes')
    source = _replace_once(source, "            'line_size': merged_size, 'char_size': merged_char,\n",
                           "            'line_size': merged_size, 'char_size': merged_char,\n"
                           "            'min_line_stay': _min_line_stay_options(data.get('min_line_stay')),\n",
                           'Load minimum lyric stay preferences')
    source = _replace_once(source, 'def save_ext_settings(payload):\n',
                           'def save_ext_settings(payload, *, typography_tracks=None):\n', 'Support atomic song override edits')
    source = _replace_once(source, '        merged = _deep_merge(base, patch)\n',
                           """        merged = _deep_merge(base, patch)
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
""", 'Remove retired taskbar settings and replace only the edited song overrides')
    source = _replace_once(source, """def _default_char_size_cfg():
    return {'enabled': False, 'min_pt': 22, 'max_pt': 40, 'mode': 'uniform',
            'avoid_adjacent_equal': True}
""", """def _default_char_size_cfg():
    return {'enabled': False, 'scope': 'relative', 'delta_pct': 25, 'min_pt': 22, 'max_pt': 40,
            'mode': 'uniform', 'avoid_adjacent_equal': True}
""", 'Default per-character sizing to relative composition')
    source = _replace_once(source, """    identity = str(_LINE_SIZE_TRACK.get('identity') or '')
    seed = char_size_seed(identity, line_index, text, cfg)
    lo = max(CHAR_SIZE_MIN_PT, min(CHAR_SIZE_MAX_PT, _as_int(cfg.get('min_pt'), 22)))
    hi = max(lo, min(CHAR_SIZE_MAX_PT, _as_int(cfg.get('max_pt'), 40)))
    key = (seed, lo, hi, str(cfg.get('mode') or 'uniform'), text)
""", """    identity = str(_LINE_SIZE_TRACK.get('identity') or '')
    line_pt = _typography_line_pt(window) if cfg.get('scope') != 'absolute' else 0
    lo, hi = _typography_char_range(cfg, line_pt)
    seed = char_size_seed(identity, line_index, text, cfg)
    seed += _TYPOGRAPHY_REROLLS.get(_clean(identity), 0)
    key = (seed, lo, hi, str(cfg.get('mode') or 'uniform'), bool(cfg.get('avoid_adjacent_equal', True)), text)
""", 'Use the current line basis for relative character scales and enable actual rerolls')
    source = _replace_once(source, """        def schedule_song_atlas(window, visual_style=None, prewarm_only=False):
            cfg = char_size_cfg()
            if cfg.get('enabled') and not line_size_cfg().get('enabled'):
                base_pt = max(CHAR_SIZE_MIN_PT, min(CHAR_SIZE_MAX_PT, _as_int(cfg.get('min_pt'), 22)))
                if visual_style is None:
                    visual_style = (window.font, window.text_color, window.glow_color)
                if isinstance(visual_style, tuple) and len(visual_style) == 3:
                    font, text_color, glow_color = visual_style
                    font = QFont(font)
                    font.setPointSize(base_pt)
                    visual_style = (font, text_color, glow_color)
            return schedule_pre(window, visual_style=visual_style, prewarm_only=prewarm_only)
""", """        def schedule_song_atlas(window, visual_style=None, prewarm_only=False):
            return _typography_schedule_atlas(schedule_pre, window, visual_style, prewarm_only, QFont)
""", 'Align song atlas sizing with the effective typography layer')
    source = _replace_once(source, """        try:
            _STATE['climax_patch'] = bool(_patch_climax_fx(module_globals))
""", """        try:
            _patch_min_line_stay(module_globals)
        except Exception as exc:
            log('每句最小出场停留安装失败', exc=exc)
        try:
            _STATE['climax_patch'] = bool(_patch_climax_fx(module_globals))
""", 'Install visual minimum-stay hooks after existing typography hooks')
    exit_marker = EXIT_RENDER_SMOOTHNESS_MARKER + '\n'
    return _replace_once(source, exit_marker, LYRIC_PRESENTATION_MARKER + '\n' + LYRIC_PRESENTATION.lstrip('\n')
                         + exit_marker, 'Add lyric presentation configuration and runtime')


SPLAYER_LYRIC_FRESHNESS_MARKER = '# limbus-splayer-lyric-freshness-v1'
SPLAYER_LYRIC_FRESHNESS = r'''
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


'''


def _integrate_splayer_lyric_freshness(source):
    if SPLAYER_LYRIC_FRESHNESS_MARKER in source:
        return source
    loader = 'def _make_cache_loader(original):\n'
    block = SPLAYER_LYRIC_FRESHNESS_MARKER + '\n' + SPLAYER_LYRIC_FRESHNESS.lstrip('\n')
    source = _replace_once(source, loader, block + loader, 'SPlayer automatic cache helpers')
    save = '            return _splayer_write_ai_lyric(saved, previous, record, ttml, overwrite, before_commit=before_commit)\n'
    source = _replace_once(source, save, save.replace('return ', 'result = '), 'Capture TTML commit')
    rewrite = '\n\n\ndef splayer_rewrite_ai_lyric(review_id):'
    source = _replace_once(source, rewrite, '''
    if result.get('ok'):
        _evict_auto_lyric_cache_for_track(_get_ext_panel(), track['title'], track['artist'], track.get('id'))
    return result''' + rewrite, 'Invalidate after releasing TTML store lock')
    wake = '            revision = int(self._lyric_revision or 0)\n            wake = self._wake_event\n'
    source = _replace_once(source, wake, wake + '''            cache_track = (pushed_title or self._title, pushed_artist or self._artist,
                           pushed_id or self._track_id)
        _evict_auto_lyric_cache_for_track(_get_ext_panel(), *cache_track)
''', 'Invalidate accepted SPlayer lyric pushes')
    changed = '            if changed_track:\n                self._lyric_write_epoch += 1\n                self._lyric = None\n'
    source = _replace_once(source, changed, changed + "                self._lyric_sig = ''\n",
                           'Reset SPlayer lyric signature across tracks')
    source = _replace_once(source, '    refetched = False\n    if loaded_song:\n', '''    _evict_auto_lyric_cache_for_track(panel, title, artist, track_id)
    refetched = False
    if loaded_song and (not title or _splayer_title_match(loaded_song, title)):
''', 'Only refetch the currently loaded song')
    source = _replace_once(source, '''                if cur_rev > 0 and cur_rev != prev_rev:
                    panel._ext_splayer_seen_track = cur_tid
                    panel._ext_splayer_seen_rev = cur_rev
                    _sync_splayer_lyric_ready(panel, state, cur_tid, cur_rev)
                elif cur_tid and not prev_tid:
                    panel._ext_splayer_seen_track = cur_tid
                    panel._ext_splayer_seen_rev = cur_rev
            elif state.get('online') and state.get('track_id'):
                panel._ext_splayer_seen_track = str(state.get('track_id') or '')
''', '''                if cur_rev > 0 and (cur_rev != prev_rev or cur_tid != prev_tid):
                    if _sync_splayer_lyric_ready(panel, state, cur_tid, cur_rev):
                        panel._ext_splayer_seen_track = cur_tid
                        panel._ext_splayer_seen_rev = cur_rev
''', 'Retry SPlayer ready revisions until armed')
    source = _replace_once(source, '''    if not hint_text or 'splayer' not in hint_text:
''', '''    if source_text == 'splayer-direct' and _splayer_enabled_fast() and _SPLAYER.get('takeover_active'):
        return True
    if not hint_text or 'splayer' not in hint_text:
''', 'Accept an active SPlayer clock with the default process hint')
    source = _replace_once(source, '''    def warmup(panel):
        if not selected(panel):
            return original_warmup(panel)
        try:
''', '''    def warmup(panel):
        was_selected = getattr(panel, '_ext_splayer_last_selected', None)
        panel._ext_splayer_last_selected = selected(panel)
        if not panel._ext_splayer_last_selected:
            return original_warmup(panel)
        try:
            switched = was_selected is False or (
                was_selected is None and getattr(panel, '_zero_touch_player', '') not in ('', SPLAYER_PLAYER_NAME))
            if switched and panel.auto_track_check.isChecked():
                panel._ext_splayer_zero_touch_stopped = False
''', 'Rearm on explicit switch back to SPlayer')
    stop = "    original_stop = getattr(panel_cls, 'stop', None)\n"
    source = _replace_once(source, stop, '''    original_start = getattr(panel_cls, 'start', None)
    if callable(original_start):
        @functools.wraps(original_start)
        def start(panel, *args, **kwargs):
            panel._ext_splayer_zero_touch_stopped = False
            return original_start(panel, *args, **kwargs)

        panel_cls.start = start

''' + stop, 'Clear manual SPlayer stop on Start')
    stopped = '            panel._ext_splayer_zero_touch_stopped = True\n'
    source = _replace_once(source, stopped, stopped + '''            try:
                panel._ext_splayer_last_selected = selected(panel)
            except Exception:
                panel._ext_splayer_last_selected = None
''',
                           'Remember player at manual stop')
    for anchor, extra in (
        ("            _purge_identity_conflicts(self, reason='load')\n", '            _evict_saved_ai_lyric_cache(self)\n'),
        ('        _install_splayer_player_option(panel)\n', "        _EXT_PANEL['ref'] = _weak(panel)\n"),
        ("            loader = getattr(panel_cls, '_load_auto_lyric_cache_from_disk', None)\n",
         '            _patch_splayer_auto_search(panel_cls)\n'),
    ):
        source = _replace_once(source, anchor, extra + anchor, 'SPlayer cache hook: ' + anchor.strip())
    return source


SPLAYER_SYNC_MODE_MARKER = '# limbus-splayer-sync-mode-v1'
SPLAYER_SYNC_MODE = r'''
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


def _splayer_build_mode_card(panel, anchor, check, label, review, upload, plugin):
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

    return refresh


'''


def _integrate_splayer_sync_mode(source):
    if SPLAYER_SYNC_MODE_MARKER in source:
        return source
    register = 'def _register_splayer_player_spec(module_globals):\n'
    block = SPLAYER_SYNC_MODE_MARKER + '\n' + SPLAYER_SYNC_MODE.lstrip('\n')
    source = _replace_once(source, register, block + register, 'Add layered player and sync UI')
    for anchor, extra in (
        ('    """Add SPlayer-Next to the host ``DEFAULT_PLAYERS`` mapping (never overwrite)."""\n',
         '    _splayer_filter_player_options(module_globals)\n'),
        ('    """Inject SPlayer-Next into ``panel.players`` / ``player_combo`` once."""\n',
         "    _splayer_prune_players(getattr(panel, 'players', None))\n"),
        ("        log('SPlayer-Next播放器选项注入失败', exc=exc)\n",
         "    _splayer_restore_player(panel, legacy=_splayer_legacy_selection(panel, _G))\n"),
        ("    _MIXED['check'] = check\n", "    _MIXED['btn'] = prio_btn\n"),
        ("                'word_timed': bool(self._lyric[3]) if self._lyric else False,\n",
         "                'has_translation': bool(self._lyric and self._lyric[1]),\n"),
        ("        'word_timed': bool(info.get('word_timed')),\n",
         "        'has_translation': bool(info.get('has_translation')),\n"),
    ):
        source = _replace_once(source, anchor, anchor + extra, 'Sync mode hook: ' + extra.strip())

    source = _replace_once(source, "        self.button.setText('AI乐评(%d)' % self.count if self.count else 'AI乐评')\n",
                           "        self.button.setToolTip('阅读 AI 乐评历史（%d 条），右键可重新显示桌面悬浮入口。' % self.count)\n",
                           'Keep mode action captions stable')
    start = source.index('def _install_splayer_direct_ui(panel):\n')
    end = source.index("\n    _STATE['splayer_ui'] = True", start)
    ui = source[start:end]
    ui = _workbench_section(ui, '    anchor = (', '    q = _qt()\n', '''    anchor = (_MIXED.get('btn') or getattr(panel, 'player_combo', None)
              or getattr(panel, 'source_combo', None) or getattr(panel, '_ext_typography_card', None)
              or getattr(panel, 'h51_size_range_check', None))
    if anchor is None:
        return False
''')
    for name, width in (('upload_btn', 86), ('plugin_btn', 78)):
        ui = ui.replace('    try:\n        %s.setMaximumWidth(%d)\n    except Exception:\n        pass\n' % (name, width), '')
    ui = _replace_once(ui, '    def _refresh_status(*_args):\n', '''    refresh_mode = _splayer_build_mode_card(panel, anchor, check, label, review_btn, upload_btn, plugin_btn)
    if refresh_mode is None:
        return False

    def _refresh_status(*_args):
''', 'Build SPlayer mode card')
    ui = _replace_once(ui, '            label.setText(short_text)\n', '            refresh_mode(state)\n', 'Refresh layered mode')
    ui = re.sub(r'(?m)^ +short_text = .*\n', '', ui)
    ui = _workbench_section(ui, '    _refresh_status()\n    if not _insert_after(anchor,',
                            '    panel._ext_splayer_check = check\n', '')
    ui = _replace_once(ui, '    panel._ext_splayer_ai_review_btn = review_btn\n    _splayer_ai_review_refresh(panel)\n',
                       '''    panel._ext_splayer_ai_review_btn = review_btn
    panel._ext_sync_mode_refresh = _safe_slot(_refresh_status)
    combo = getattr(panel, 'player_combo', None)
    if combo is not None:
        combo.currentTextChanged.connect(panel._ext_sync_mode_refresh)
    _refresh_status()
''', 'Refresh player mode on selection')
    return source[:start] + ui + source[end:]


SYNC_COMPARE_MARKER = '# limbus-sync-mode-comparison-v1'
SYNC_COMPARE = r'''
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


'''


def _integrate_sync_mode_compare(source):
    if SYNC_COMPARE_MARKER in source:
        return source
    for anchor in (
        "def _splayer_default_cfg():\n    return {'enabled': True, 'host': SPLAYER_DEFAULT_HOST,",
        "out['enabled'] = _splayer_as_bool(section.get('enabled'), True)",
        "        return bool(splayer_direct_cfg(peek=True).get('enabled'))\n    except Exception:\n        return True\n",
    ):
        # Only change the last boolean: the fast path must keep peek=True.
        before, _, after = anchor.rpartition('True')
        source = _replace_once(source, anchor, before + 'False' + after, 'Default direct sync to off')
    build = 'def _splayer_build_mode_card(panel, anchor, check, label, review, upload, plugin):\n'
    source = _replace_once(source, build, SYNC_COMPARE_MARKER + '\n' + SYNC_COMPARE.lstrip('\n') + build,
                           'Install mode comparison dialog')
    source = _replace_once(source, '    actions.addStretch(1)\n    body.addLayout(actions)\n', '''    actions.addStretch(1)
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
    actions.addWidget(compare)
    body.addLayout(actions)
''', 'Add comparison at right of actions')
    mode = "            card.setProperty('syncMode', mode)\n"
    source = _replace_once(source, mode, mode + '''            compare_refresh = getattr(panel, '_ext_sync_compare_refresh', None)
            if callable(compare_refresh):
                compare_refresh(strong)
''', 'Keep comparison current while the dialog is open')
    direct = "            _splayer_trigger_ai_plugin_autoinstall(reason='direct-enabled')\n            _splayer_bridge(auto_start=True)\n"
    source = _replace_once(source, direct, direct + '            _splayer_select_mode_player(panel, True)\n',
                           'Enter direct mode even before SPlayer starts playing')
    connect = '        combo.currentTextChanged.connect(panel._ext_sync_mode_refresh)\n'
    return _replace_once(source, connect, connect + '''        # Only explicit user selections should turn off an existing direct configuration.
        def choose_player():
            name = combo.currentText()
            if name:
                check.setChecked(name == SPLAYER_PLAYER_NAME)

        if hasattr(combo, 'activated'):
            combo.activated.connect(_safe_slot(choose_player))
''', 'Return to standard mode on explicit player selection')


OFFICIAL_FOOTER_MARKER = '# limbus-official-footer-v1'
OFFICIAL_FOOTER = r'''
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
    footer_row.insertWidget(0, note, 1)
    footer_row.addWidget(hub)
    panel._ext_official_hub_btn = hub


'''


def _integrate_official_footer(source):
    if OFFICIAL_FOOTER_MARKER in source:
        return source
    anchor = 'def _install_typography_hierarchy_ui(panel):\n'
    source = _replace_once(source, anchor, OFFICIAL_FOOTER_MARKER + '\n' + OFFICIAL_FOOTER.lstrip('\n') + anchor,
                           'Add official footer helper')
    install = '    try:\n        _install_typography_hierarchy_ui(panel)\n'
    return _replace_once(source, install, '''    try:
        _cleanup_legacy_author_footer(panel)
    except Exception as exc:
        log('初始化官网发布页入口失败', exc=exc)
''' + install, 'Replace legacy panel footer')


def _integrate(source, plugin_bytes):
    plugin_source = plugin_bytes.decode('utf-8')
    header = re.match(r'\ufeff?\s*/\*([\s\S]*?)\*/', plugin_source)
    if header is None or not re.search(r'^\s*\*?\s*@id\s+' + re.escape(PLUGIN_ID) + r'\s*$',
                                       header[1], re.MULTILINE):
        raise ValueError(f'Expected JavaScript plugin metadata with @id {PLUGIN_ID}')
    was_integrated = EMBED_START in source
    source = _embed_plugin(source, plugin_bytes)
    # The freshness upgrade extends the zero-touch wrapper in place.
    if SPLAYER_LYRIC_FRESHNESS_MARKER not in source:
        source = _integrate_splayer_zero_touch(source)
    if WORKBENCH_MARKER in source:
        if WORKBENCH_RELIABILITY_MARKER not in source:
            source = _upgrade_workbench_reliability(source)
        source = _integrate_splayer_ai_relay(_integrate_splayer_topmost(source))
        source = _integrate_screen_guard_and_spacing(_integrate_exit_render_smoothness(source))
        source = _integrate_splayer_lyric_freshness(_integrate_lyric_presentation(source))
        return _integrate_official_footer(_integrate_sync_mode_compare(_integrate_splayer_sync_mode(source)))

    discovery = 'def _splayer_port_from_api(value, depth=0):\n'
    ingest = '    def ingest_pushed_lyrics(self, payload):\n'
    pair_init = "        self._last_error = ''\n        self._pairing = None\n"
    pair_stop = '            self._thread = None\n            self._pairing = None\n'
    paths = "                if path not in ('/notify', '/push-lyrics'):\n"
    listening = 'endpoints=/ping,/status,/notify,/push-lyrics'
    edits = [
        (discovery, ROOT_DISCOVERY.lstrip('\n') + discovery, 'Plugin directory discovery'),
        (pair_init, pair_init.replace('self._pairing = None', 'self._pairings = {}'), 'Pairings initialization'),
        (pair_stop, pair_stop.replace('self._pairing = None', 'self._pairings.clear()'), 'Pairings shutdown'),
        (PAIR_OLD, PAIR_NEW, 'Pairing and authorization'),
        (paths, paths.replace("'/push-lyrics'", "'/push-lyrics', '/push-ai-lyrics'"), 'POST route'),
        (POST_OLD, POST_NEW, 'Authenticated POST dispatch'),
        (listening, listening + ',/push-ai-lyrics', 'Endpoint log'),
        (ingest, AI_LYRIC_PUSH.lstrip('\n') + ingest, 'AI lyric ingest'),
        (ONLINE_ANCHOR, ONLINE_NEW, 'Online auto-install hook'),
        (AUTO_START_ANCHOR, AUTO_START_ANCHOR + "    _splayer_trigger_ai_plugin_autoinstall(reason='auto-start')\n",
         'Direct bridge startup hook'),
        (SELECT_ANCHOR, "    _splayer_trigger_ai_plugin_autoinstall(reason='player-selected')\n" + SELECT_ANCHOR,
         'Player selection hook'),
        (UI_REFRESH_ANCHOR, UI_REFRESH_NEW, 'AI plugin tooltip'),
        (UI_TOGGLE_ANCHOR, UI_TOGGLE_NEW, 'Direct bridge toggle hook'),
        (UI_EXPORT_ANCHOR, UI_EXPORT_NEW, 'Export button installation'),
        (UI_DIALOG_ANCHOR, UI_DIALOG_NEW, 'Export dialog'),
    ]
    if not was_integrated:
        for before, after, label in edits:
            source = _replace_once(source, before, after, label)

    pair_method = '''    def pair(self, client, origin):
        with self._lock:
            if self._httpd is None:
                raise _SPlayerRequestError(503, 'bridge-unavailable')
''' + PAIR_NEW
    pair_fields = '''        self._pairings = {}
        self._track_event = None
        self._lyric_event = None
'''
    stop_fields = '''            self._pairings.clear()
            self._track_event = None
            self._lyric_event = None
'''
    ingest_store = '''            self._lyric_write_epoch += 1
            self._lyric = (str(main_lyric), str(trans_lyric or ''),
'''
    poll_store = '''                self._lyric = (str(main_lyric), str(trans_lyric or ''),
'''
    overlay_initial = "        self._lyric_sig = ''\n        self._lyric_attempt_mono = 0.0\n"
    overlay_reconnect = "                self._track_path = ''\n                self._track_source = ''\n"
    new_track = "            self._track_id_raw = raw_track_id\n"
    empty_poll = "                        self._lyric_empty = True\n                        self._lyric = None\n"
    apply_ai = '''            previous_revision = self._lyric_revision
            try:
                result = self.ingest_pushed_lyrics(payload)
'''
    revisions = [
        (pair_fields, "        self._pairings = {}\n        self._legacy_pairing = None\n", 'Pairing records'),
        (stop_fields, "            self._pairings.clear()\n            self._legacy_pairing = None\n", 'Pairing cleanup'),
        (pair_method, PAIR_SESSIONS, 'Pairing proof and retention'),
        ('                    token = endpoint.pair(client, origin)\n',
         '                    token = endpoint.pair(client, origin, token)\n', 'Pairing credential'),
        ("                           '/notify': 'POST', '/push-lyrics': 'POST'}\n",
         "                           '/notify': 'POST', '/push-lyrics': 'POST', '/push-ai-lyrics': 'POST'}\n",
         'AI lyric preflight'),
        (SESSION_READ, SESSION_READ_NEW, 'Session sequence validation'),
        ('                endpoint._track_event = (sequence, key)\n',
         "                pairing['track_event'] = (sequence, key)\n"
         "                endpoint._legacy_pairing = pairing_key\n", 'Session track event'),
        ('                endpoint._lyric_event = (sequence, key, push, result)\n',
         "                pairing['lyric_event'] = (sequence, key, push, result)\n"
         "                endpoint._legacy_pairing = pairing_key\n", 'Session lyric event'),
        (overlay_initial, "        self._ai_trans_overlay = None\n" + overlay_initial, 'Initialize AI lyric overlay'),
        (overlay_reconnect, overlay_reconnect + '                self._ai_trans_overlay = None\n',
         'Clear AI overlay on reconnect'),
        (apply_ai, "            endpoint._pairings[(client, origin)]['authenticated'] = True\n"
         + apply_ai.replace('ingest_pushed_lyrics(payload)', 'ingest_pushed_lyrics(payload, from_ai=True)'),
         'Install AI lyric overlay'),
        (ingest, OVERLAY_HELPER.lstrip('\n') + ingest.replace('payload):', 'payload, *, from_ai=False):'),
         'AI overlay reconciliation'),
        (ingest_store, '''            key = _splayer_plugin_track_key(track) or _splayer_plugin_track_key({
                'id': self._track_id_raw, 'path': self._track_path,
            })
            trans_lyric = self._merge_ai_translation(key, main_lyric, trans_lyric, from_ai=from_ai)
''' + ingest_store, 'Apply AI overlay to pushed lyrics'),
        (new_track, '''            if self._ai_trans_overlay and self._ai_trans_overlay[0] != _splayer_plugin_track_key({
                    'id': raw_track_id, 'path': track_path,
            }):
                self._ai_trans_overlay = None
''' + new_track, 'Invalidate AI overlay on track change'),
        (empty_poll, '                        self._ai_trans_overlay = None\n' + empty_poll,
         'Invalidate AI overlay on empty lyrics'),
        (poll_store, '''                key = _splayer_plugin_track_key({'id': self._track_id_raw, 'path': self._track_path})
                trans_lyric = self._merge_ai_translation(key, main_lyric, trans_lyric)
''' + poll_store, 'Apply AI overlay to polled lyrics'),
    ]
    for before, after, label in revisions:
        source = _replace_once(source, before, after, label)

    review_route = "                if path not in ('/notify', '/push-lyrics', '/push-ai-lyrics'):\n"
    review_preflight = "                           '/notify': 'POST', '/push-lyrics': 'POST', '/push-ai-lyrics': 'POST'}\n"
    review_dispatch = '''                if path == '/push-ai-lyrics':
                    result = bridge._apply_ai_lyric_push(endpoint, client, origin, token, payload)
                else:
'''
    lyric_handler = '    def _apply_ai_lyric_push(self, endpoint, client, origin, token, payload):\n'
    install_ui = 'def _install_splayer_direct_ui(panel):\n'
    refresh_ui = '''    def _refresh_status(*_args):
        try:
            state = splayer_direct_status()
'''
    mount_ui = '''    plugin_btn.clicked.connect(_safe_slot(_export_plugin_clicked))
    _refresh_status()
    if not _insert_after(anchor, [check, label, upload_btn, plugin_btn]):
'''
    panel_plugin_button = '    panel._ext_splayer_plugin_btn = plugin_btn\n'
    review_structure = [
        (review_route, review_route.replace("'/push-ai-lyrics')", "'/push-ai-lyrics', '/push-ai-review')"),
         'AI review route'),
        (review_preflight, review_preflight + "                methods['/push-ai-review'] = 'POST'\n",
         'AI review preflight'),
        (review_dispatch, review_dispatch.replace('                else:\n',
         "                elif path == '/push-ai-review':\n"
         '                    result = bridge._apply_ai_review_push(endpoint, client, origin, token, payload)\n'
         '                else:\n'), 'AI review dispatch'),
        ("endpoints=/ping,/status,/notify,/push-lyrics,/push-ai-lyrics",
         "endpoints=/ping,/status,/notify,/push-lyrics,/push-ai-lyrics,/push-ai-review", 'AI review endpoint log'),
        (refresh_ui, '''    review_btn = Widgets.QPushButton('AI乐评')
    review_btn.setObjectName('extSplayerAiReviewBtn')
    review_btn.setToolTip('阅读 AI 乐评历史，右键可重新显示桌面悬浮入口。')

    def _refresh_status(*_args):
        _splayer_ai_review_refresh(panel)
        try:
            state = splayer_direct_status()
''', 'Add AI review button and poll history revision'),
        (mount_ui, '''    plugin_btn.clicked.connect(_safe_slot(_export_plugin_clicked))
    review_btn.clicked.connect(_safe_slot(lambda: _splayer_ai_review_open(panel)))
    _refresh_status()
    if not _insert_after(anchor, [check, label, upload_btn, plugin_btn, review_btn]):
''', 'Mount AI review button'),
        (panel_plugin_button, panel_plugin_button + '''    panel._ext_splayer_ai_review_btn = review_btn
    _splayer_ai_review_refresh(panel)
''', 'Initialize the desktop AI review badge'),
    ]
    if '    def _apply_ai_review_push(self, endpoint, client, origin, token, payload):\n' not in source:
        review_structure.append((lyric_handler, REVIEW_PUSH + lyric_handler, 'Authenticated AI review ingest'))
    if 'def _splayer_ai_review_rows(' not in source:
        review_structure.append((install_ui, REVIEW_STORE.lstrip('\n') + REVIEW_UI.lstrip('\n') + install_ui,
                                 'AI review store and Qt'))
    already_has_lyric_save = "                elif path == '/save-ai-lyric':\n" in source
    for before, after, label in review_structure:
        if already_has_lyric_save and label in ('AI review route', 'AI review dispatch'):
            continue
        source = _replace_once(source, before, after, label)

    load_head = '''def _splayer_ai_review_rows():
    """Read or reuse the history with the review lock held."""
    state = _SPLAYER_AI_REVIEWS
    path = splayer_ai_reviews_path()
    if state['rows'] is not None and state['path'] == path:
'''
    load_tail = '''    except (OSError, ValueError, RecursionError) as exc:
        log('读取AI乐评历史失败', exc=exc)
    rows.sort(key=lambda row: row['updated_at'], reverse=True)
    if state['path'] is not None and state['path'] != path:
        state['revision'] += 1
    state.update(path=path, rows=rows[:500], pending_popup_id=None)
    return state['rows']
'''
    commit_head = '''def _splayer_ai_review_commit(rows, popup_id=None):
    """Publish an update only after the atomic disk write has succeeded."""
    state = _SPLAYER_AI_REVIEWS
    try:
        _write_json_atomic(state['path'], rows)
'''
    widget_close = '''        def closeEvent(self, event):
            self.save_geometry()
            event.ignore()
            self.hide()
'''
    audit_edits = [
        (load_head, load_head.replace('_rows():', '_rows(*, reread=False):')
         .replace("    if state['rows'] is not None", "    if not reread and state['rows'] is not None"),
         'Reload AI history before edits'),
        ('''            if not _splayer_ai_review_content_is_valid(row):
                continue
            record_id = _splayer_ai_review_text(row.get('id'), 128)
            if not record_id or record_id in ids:
                continue
''', '''            if not _splayer_ai_review_content_is_valid(row):
                raise ValueError('invalid review record')
            record_id = row.get('id')
            if not isinstance(record_id, str) or len(record_id) > 128 or not record_id.strip():
                raise ValueError('invalid review ID')
            record_id = record_id.strip()
            if record_id in ids:
                raise ValueError('duplicate review ID')
''', 'Reject malformed history records'),
        (load_tail, '''    except (OSError, ValueError, RecursionError) as exc:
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
''', 'Distinguish unavailable history from empty history'),
        ('return [dict(row) for row in _splayer_ai_review_rows()\n',
         'return [dict(row) for row in (_splayer_ai_review_rows() or ())\n', 'Read unavailable history safely'),
        (commit_head, commit_head.replace('popup_id=None):', 'popup_id=None, *, path=None):')
         .replace("    try:\n        _write_json_atomic(state['path'], rows)",
                  "    path = state['path'] if path is None else path\n    try:\n        _write_json_atomic(path, rows)"),
         'Allow explicit history reset'),
        ("    state.update(rows=rows, revision=state['revision'] + 1,\n",
         "    state.update(path=path, rows=rows, revision=state['revision'] + 1,\n", 'Publish committed history path'),
        ("        rows = _splayer_ai_review_rows()\n        if track_key:\n",
         "        rows = _splayer_ai_review_rows(reread=True)\n"
         "        if rows is None:\n            return {'ok': False, 'reason': 'review-store-corrupt'}\n"
         "        if track_key:\n", 'Protect unreadable history from additions'),
        ("        rows = _splayer_ai_review_rows()\n        retained =",
         "        rows = _splayer_ai_review_rows(reread=True)\n"
         "        if rows is None:\n            return {'ok': False, 'reason': 'review-store-corrupt'}\n"
         "        retained =", 'Protect unreadable history from deletions'),
        ("        _splayer_ai_review_rows()\n        return _splayer_ai_review_commit([])\n",
         "        return _splayer_ai_review_commit([], path=splayer_ai_reviews_path())\n", 'Clear history explicitly'),
        ("            raise _SPlayerRequestError(500, 'review-storage-failed')\n",
         "            raise _SPlayerRequestError(500, result['reason'])\n", 'Report corrupt history over HTTP'),
        ("            super().__init__(None, flags)\n            self.controller = controller\n",
         "            super().__init__(None, flags)\n"
         "            self.setAttribute(Qt.WA_DeleteOnClose, False)\n"
         "            self.controller = controller\n", 'Keep closed review window reusable'),
        (widget_close, '''        def closeEvent(self, event):
            self.save_geometry()
            event.accept()
''', 'Accept review window close events'),
        ("        self.revision = None\n        self.count = 0\n",
         "        self.revision = None\n        self.count = 0\n        self.store_unreadable = False\n",
         'Track unavailable history in the window'),
        ('''            self.count = len(_splayer_ai_review_rows())
            revision = state['revision']
            if revision == self.revision:
                return
            popup = state['pending_popup_id']
            state['pending_popup_id'] = None
            self.revision = revision
''', '''            rows = _splayer_ai_review_rows()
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
''', 'Keep desktop history refresh safe on read errors'),
        ('            self.clear_button.setEnabled(bool(total))\n',
         '            self.clear_button.setEnabled(bool(total) or self.controller.store_unreadable)\n',
         'Allow confirmed recovery from unreadable history'),
    ]
    for before, after, label in audit_edits:
        source = _replace_once(source, before, after, label)

    review_cors = "                methods['/push-ai-review'] = 'POST'\n"
    review_post_path = "                if path not in ('/notify', '/push-lyrics', '/push-ai-lyrics', '/push-ai-review'):\n"
    review_post = '''                elif path == '/push-ai-review':
                    result = bridge._apply_ai_review_push(endpoint, client, origin, token, payload)
                else:
'''
    lyric_push_return = '''            return dict(result, revision=self._lyric_revision)

    def _merge_ai_translation('''
    review_layout = '''            layout = Widgets.QVBoxLayout(self)
            layout.setContentsMargins(14, 14, 14, 14)
            toolbar = Widgets.QHBoxLayout()
            self.on_top = Widgets.QCheckBox('总是置顶')
'''
    review_footer = '            reading.addLayout(footer)\n'
    ui_refresh = '''    def refresh(self):
        state = _SPLAYER_AI_REVIEWS
'''
    tab_show = '        def present_review(self, review_id=None, activate=True):\n'
    ttml_edits = [
        (review_cors, review_cors + "                methods['/save-ai-lyric'] = 'POST'\n", 'TTML save preflight'),
        (review_post_path, review_post_path.replace("'/push-ai-review')", "'/push-ai-review', '/save-ai-lyric')"),
         'TTML save path'),
        (review_post, review_post.replace('                else:\n',
         "                elif path == '/save-ai-lyric':\n"
         '                    result = bridge._apply_ai_lyric_save(endpoint, client, origin, token, payload)\n'
         '                else:\n'), 'Dispatch authorized TTML saves'),
        (lyric_handler, AI_LYRIC_SAVE_ROUTE + lyric_handler, 'TTML bridge handler'),
        (lyric_push_return, '''            response = dict(result, revision=self._lyric_revision)
        if payload.get('saveToPlayer') is True and _splayer_ai_lyric_auto_save_enabled():
            response['saved'] = splayer_save_ai_lyric_to_player(payload)
        return response

    def _merge_ai_translation(''', 'Optionally save successful lyric pushes'),
        (review_layout, '''            desktop_layout = Widgets.QVBoxLayout(self)
            desktop_layout.setContentsMargins(4, 4, 4, 4)
            self.tabs = Widgets.QTabWidget(self)
            desktop_layout.addWidget(self.tabs)
            review_page = Widgets.QWidget()
            self.tabs.addTab(review_page, 'AI 乐评')
''' + review_layout.replace('Widgets.QVBoxLayout(self)', 'Widgets.QVBoxLayout(review_page)'),
         'Keep review controls in their original layout inside the first tab'),
        (review_footer, review_footer + '''
            self.ai_lyrics_tab = _splayer_ai_lyrics_tab(q)
            self.tabs.addTab(self.ai_lyrics_tab, 'AI 双语歌词（回传播放器）')
            self.tabs.currentChanged.connect(
                lambda index: self.ai_lyrics_tab.refresh(force=True) if index == 1 else None)
''', 'Mount the bilingual lyric tab'),
        (tab_show, tab_show + '            self.tabs.setCurrentIndex(0)\n', 'Present reviews on the review tab'),
        (ui_refresh, '''    def refresh(self):
        page = getattr(self.window, 'ai_lyrics_tab', None)
        if page is not None:
            page.refresh()
        state = _SPLAYER_AI_REVIEWS
''', 'Poll lyric state independently of review changes'),
    ]
    for before, after, label in ttml_edits:
        source = _replace_once(source, before, after, label)
    lyric_store_anchor = '\n_SPLAYER_AI_LYRICS = {'
    lyric_ui = AI_LYRIC_STORE.lstrip('\n') + AI_LYRIC_TAB.lstrip('\n')
    if lyric_store_anchor in source:
        if source.count(lyric_store_anchor) != 1 or source.count(install_ui) != 1:
            raise ValueError('TTML store and desktop tab: expected one integration section')
        start = source.index(lyric_store_anchor) + 1
        end = source.index(install_ui, start)
        source = source[:start] + lyric_ui + source[end:]
    else:
        source = _replace_once(source, install_ui, lyric_ui + install_ui, 'TTML store and desktop tab')
    source = _integrate_workbench(source)
    source = source.replace(EMBED_END, EMBED_END + '\n' + WORKBENCH_MARKER, 1)
    source = _integrate_splayer_topmost(_upgrade_workbench_reliability(source))
    source = _integrate_exit_render_smoothness(_integrate_splayer_ai_relay(source))
    source = _integrate_lyric_presentation(_integrate_screen_guard_and_spacing(source))
    source = _integrate_splayer_sync_mode(_integrate_splayer_lyric_freshness(source))
    return _integrate_official_footer(_integrate_sync_mode_compare(source))


def apply_limbus_ai_integration(ext_manager_path, ai_plugin_js_path, output_path):
    """Write the integrated manager, updating only the bundled bytes on reapplication."""
    manager = Path(ext_manager_path)
    output = Path(output_path)
    original = manager.read_bytes().decode('utf-8')
    normalized = original.replace('\r\n', '\n')
    newline = '\r\n' if original.count('\r\n') == normalized.count('\n') else '\n'
    patched = _integrate(normalized, Path(ai_plugin_js_path).read_bytes())
    data = patched.replace('\n', newline).encode('utf-8')
    compile(data, str(output), 'exec')
    if output.is_file() and output.read_bytes() == data:
        return output
    output.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode='wb', dir=output.parent,
                                         prefix='.limbus-ai-integration-', delete=False) as fh:
            temp_path = Path(fh.name)
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp_path, output)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ext_manager_path', type=Path)
    parser.add_argument('ai_plugin_js_path', type=Path)
    parser.add_argument('output_path', type=Path)
    arguments = parser.parse_args()
    try:
        result = apply_limbus_ai_integration(arguments.ext_manager_path, arguments.ai_plugin_js_path,
                                             arguments.output_path)
    except (OSError, ValueError, SyntaxError) as exc:
        parser.exit(1, f'Integration failed: {exc}\n')
    print(result)
