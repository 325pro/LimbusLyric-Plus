"""Public track lookup, offline QR rendering and a scoped NetEase playlist client."""
import base64
import json
import os
import re
import secrets
import string
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote

import requests
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


_PAREN_RE = re.compile(r"[\(（\[【][^\)）\]】]{1,80}[\)）\]】]")
_BAD_VER_RE = re.compile(r"(karaoke|instrumental|off[\s-]*vocal|8-bit|music\s*box|piano|伴奏|纯音乐|翻自|翻唱|改编|cover)", re.I)
_SEARCH_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def _norm(value):
    return "".join(c for c in unicodedata.normalize("NFKC", str(value)).casefold() if c.isalnum())


def _strip_parens(value):
    return " ".join(_PAREN_RE.sub(" ", str(value or "")).split()).strip()


def _best(rows, title, artist, qq=False):
    wanted = _norm(title)
    wanted_clean = _norm(_strip_parens(title))
    if not wanted:
        return ""
    want_bad = bool(_BAD_VER_RE.search(str(title or "")))
    names = {_norm(x) for x in re.split(r"[/、,&，;；×]", _strip_parens(artist or ""))} - {""}
    artist_full = _norm(artist or "")
    best, result = 0, ""
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        name = str(row.get("title") or row.get("songname") or row.get("name") or "").strip()
        cand = _norm(name)
        cand_clean = _norm(_strip_parens(name))
        if not cand:
            continue
        if cand == wanted:
            t_score = 12
        elif wanted_clean and cand_clean == wanted_clean:
            t_score = 10
        elif wanted_clean and len(wanted_clean) >= 2 and (wanted_clean in cand_clean or cand_clean in wanted_clean):
            t_score = 6
        else:
            continue

        artists = row.get("singer") or row.get("artists") or row.get("ar") or []
        found = {_norm(a.get("name", "")) for a in artists if isinstance(a, dict)} - {""}
        found_all = "".join(sorted(found))
        a_score = 0
        if names:
            if names.issubset(found) or (artist_full and artist_full in found):
                a_score = 8
            elif any(n in f or f in n for n in names for f in found if len(min(n, f, key=len)) >= 2):
                a_score = 6
            elif artist_full and found_all:
                overlap = sum(1 for ch in set(artist_full) if ch in found_all)
                if overlap >= max(2, int(len(set(artist_full)) * 0.6)):
                    a_score = 4
                else:
                    continue
            else:
                continue

        ident = str((row.get("mid") or row.get("songmid")) if qq else row.get("id") or "")
        if ident == "None" or not re.fullmatch(r"[a-zA-Z0-9]{5,64}" if qq else r"[1-9][0-9]{0,18}", ident):
            continue
        score = t_score + a_score + (2 if name == title else 0)
        if not want_bad and _BAD_VER_RE.search(name):
            score -= 8
        if score > best:
            best, result = score, ident
    min_score = 10 if names else 10
    return result if best >= min_score else ""


def resolve_track_platform_ids(title, artist):
    ids = {"netease_song_id": "", "qq_songmid": ""}
    query = f"{title} {artist}".strip()
    if not query:
        return ids
    ne_headers = {"Referer": "https://music.163.com/", "User-Agent": _SEARCH_UA, "Accept": "application/json, text/plain, */*"}
    qq_headers = {"Referer": "https://y.qq.com/", "User-Agent": _SEARCH_UA, "Accept": "application/json, text/plain, */*"}
    for endpoint in ("https://music.163.com/api/search/get", "https://music.163.com/api/search/get/web"):
        try:
            res = requests.get(endpoint, params=dict(s=query, type=1, limit=12, offset=0),
                               headers=ne_headers, timeout=4)
            rows = (res.json().get("result") or {}).get("songs") or []
            ids["netease_song_id"] = _best(rows, title, artist)
            if ids["netease_song_id"]:
                break
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            continue
    try:
        payload = {
            "comm": {"ct": 11, "cv": "1003006"},
            "req": {
                "module": "music.search.SearchCgiService",
                "method": "DoSearchForQQMusicDesktop",
                "param": dict(query=query, search_type=0, num_per_page=12, page_num=1),
            },
        }
        res = requests.post("https://u.y.qq.com/cgi-bin/musicu.fcg", json=payload,
                            headers=qq_headers, timeout=4)
        rows = (((res.json().get("req") or {}).get("data") or {}).get("body") or {}).get("song", {}).get("list") or []
        ids["qq_songmid"] = _best(rows, title, artist, True)
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        pass
    if not ids["qq_songmid"]:
        try:
            res = requests.get("https://c.y.qq.com/soso/fcgi-bin/client_search_cp",
                               params=dict(w=query, p=1, n=12, format="json"), headers=qq_headers, timeout=4)
            rows = (((res.json().get("data") or {}).get("song") or {}).get("list")) or []
            ids["qq_songmid"] = _best(rows, title, artist, True)
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            pass
    return ids


def _gf_mul(a, b):
    result = 0
    while b:
        if b & 1:
            result ^= a
        a = (a << 1) ^ (0x11D if a & 128 else 0)
        b >>= 1
    return result


def _ecc(data, degree):
    # QR versions 3–5 at level L each have one Reed-Solomon block.
    generator, root = [1], 1
    for _ in range(degree):
        generator = [x ^ _gf_mul(y, root) for x, y in zip(generator + [0], [0] + generator)]
        root = _gf_mul(root, 2)
    parity = [0] * degree
    for word in data:
        factor = parity[0] ^ word
        parity = [x ^ _gf_mul(factor, y) for x, y in zip(parity[1:] + [0], generator[1:])]
    return parity


def render_qr_svg(text):
    raw = text.encode("utf-8")
    for version, capacity, degree in ((3, 55, 15), (4, 80, 20), (5, 108, 26)):
        if len(raw) <= capacity - 2:
            break
    else:
        raise ValueError("二维码内容过长")
    bits = f"0100{len(raw):08b}" + "".join(f"{b:08b}" for b in raw) + "0000"
    data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    data.extend([0xEC, 0x11][i % 2] for i in range(capacity - len(data)))
    stream = iter("".join(f"{v:08b}" for v in data + _ecc(data, degree)))
    n = 17 + 4 * version
    grid = [[None] * n for _ in range(n)]
    for i in range(n):
        grid[6][i] = grid[i][6] = i % 2 == 0
    for cx, cy in ((3, 3), (3, n - 4), (n - 4, 3)):
        for y in range(max(cy - 4, 0), min(cy + 5, n)):
            for x in range(max(cx - 4, 0), min(cx + 5, n)):
                grid[y][x] = max(abs(x - cx), abs(y - cy)) in (0, 1, 3)
    center = n - 7
    for y in range(center - 2, center + 3):
        for x in range(center - 2, center + 3):
            grid[y][x] = max(abs(x - center), abs(y - center)) != 1

    # Both copies of the BCH-protected format information for L, mask 0.
    primary = [(8, y) for y in range(6)] + [(8, 7), (8, 8), (7, 8)] + [(x, 8) for x in range(5, -1, -1)]
    other = [(n - 1 - i, 8) for i in range(8)] + [(8, y) for y in range(n - 7, n)]
    for positions in (primary, other):
        for i, (x, y) in enumerate(positions):
            grid[y][x] = (0x77C4 >> i) & 1
    grid[n - 8][8] = True
    right, up = n - 1, True
    while right > 0:
        if right == 6:
            right -= 1
        for y in (range(n - 1, -1, -1) if up else range(n)):
            for x in (right, right - 1):
                if grid[y][x] is None:
                    grid[y][x] = (next(stream, "0") == "1") ^ ((x + y) % 2 == 0)
        right -= 2
        up = not up
    path = "".join(f"M{x+4} {y+4}h1v1h-1z" for y, row in enumerate(grid) for x, dark in enumerate(row) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n+8} {n+8}" shape-rendering="crispEdges">'
            f'<rect width="100%" height="100%" fill="white"/><path fill="black" d="{path}"/></svg>')


_MODULUS = int(
    "e0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b72515"
    "2b3ab17a876aea8a5aa76d2e417629ec4ee341f56135fccf695280104e0312ec"
    "bda92557c93870114af6c9d05c4f7f0c3685b7a46bee255932575cce10b424d8"
    "13cfe4875d3e82047b97ddef52741d546b8e289dc6935b3ece0462db0a22b8e7", 16)


def _encrypt(payload):
    def aes(data, key):
        pad = padding.PKCS7(128).padder()
        encryptor = Cipher(algorithms.AES(key), modes.CBC(b"0102030405060708")).encryptor()
        return base64.b64encode(encryptor.update(pad.update(data) + pad.finalize()) + encryptor.finalize())

    key = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(16)).encode()
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    wrapped = pow(int.from_bytes(key, "little"), 65537, _MODULUS)
    return dict(params=aes(aes(raw, b"0CoJUm6Qyw8W8jud"), key).decode(), encSecKey=f"{wrapped:0256x}")


class NeteaseError(Exception):
    pass


def _id(value):
    return bool(re.fullmatch(r"[1-9][0-9]{0,18}", str(value)))


class NeteasePlaylistSyncer:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / "netease_bot_session.json"
        self._lock = threading.RLock()
        self._session = {}
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and saved.get("MUSIC_U"):
                os.chmod(self.path, 0o600)
                self._session = saved
        except FileNotFoundError:
            pass
        except ValueError:
            self._session = {"last_error": "登录信息损坏，请重新登录"}

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, name = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self._session, f, ensure_ascii=False)
            os.chmod(name, 0o600)
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)

    def status(self):
        state = self._session.copy()
        configured = bool(state.get("MUSIC_U"))
        circuit = bool(state.get("circuit_open"))
        return dict(configured=configured, healthy=configured and not circuit and not state.get("last_error"),
                    account_uid=state.get("account_uid", ""), account_nickname=state.get("account_nickname", ""),
                    last_sync_at=state.get("last_sync_at", 0), last_error=state.get("last_error", ""),
                    circuit_open=circuit)

    def clear_session(self):
        with self._lock:
            self.path.unlink(missing_ok=True)
            self._session = {}
            return self.status()

    def _weapi(self, path, data, cookies=None):
        base_cookies = {
            "os": "pc",
            "appver": "3.0.18.203152",
            "__remember_me": "true",
        }
        user_cookies = cookies if cookies is not None else {
            k: self._session[k] for k in ("MUSIC_U", "__csrf") if self._session.get(k)}
        merged_cookies = {**base_cookies, **user_cookies}
        csrf = merged_cookies.get("__csrf", "")
        try:
            with requests.Session() as client:
                client.trust_env = False
                response = client.post(
                    "https://music.163.com/weapi/" + path,
                    params={"csrf_token": csrf},
                    data=_encrypt(dict(data, csrf_token=csrf)),
                    cookies=merged_cookies,
                    headers={
                        "Referer": "https://music.163.com/",
                        "Origin": "https://music.163.com",
                        "User-Agent": _SEARCH_UA,
                    },
                    allow_redirects=False,
                    timeout=8,
                )
                if response.status_code == 301:
                    return {"code": 301}
                result = response.json()
                if not isinstance(result, dict):
                    raise ValueError()
                if path == "login/qrcode/client/login":
                    result["_cookies"] = {c.name: c.value for c in response.cookies
                                          if c.name in ("MUSIC_U", "__csrf")}
                return result
        except (ValueError, requests.RequestException):
            raise NeteaseError("网易云请求失败，请稍后再试") from None

    def _call(self, path, payload, cookies=None, allowed=(200,)):
        result = self._weapi(path, payload) if cookies is None else self._weapi(path, payload, cookies)
        code = int(result.get("code", 0))
        nested = result.get("body")
        if isinstance(nested, dict) and "code" in nested and code == 200:
            code = int(nested["code"])
        if code in (-460, 301):
            error = "网易云风控（-460）" if code == -460 else "网易云登录已过期（301）"
            self._session.update(circuit_open=True, last_error=error)
            if self._session.get("MUSIC_U"):
                self._save()
            raise NeteaseError(error)
        if code == 8821:
            raise NeteaseError("服务器机房 IP 触发网易云扫码风控（8821），请在自己电脑浏览器登录小号后，使用下方「手动贴入 MUSIC_U」直接绑定！")
        if code not in allowed:
            raise NeteaseError(f"网易云接口错误（{code}）")
        return result

    def qr_start(self):
        with self._lock:
            result = self._call("login/qrcode/unikey", {"type": 1}, {})
            key = result.get("unikey") or (result.get("data") or {}).get("unikey")
            if not key:
                raise NeteaseError("无法生成登录二维码")
            url = "https://music.163.com/login?codekey=" + quote(key, safe="")
            return dict(unikey=key, qr_url=url, qr_svg=render_qr_svg(url))

    def _login(self, cookies):
        if not re.fullmatch(r"[!-~]{1,4096}", cookies.get("MUSIC_U", "")) or ";" in cookies["MUSIC_U"]:
            raise NeteaseError("MUSIC_U 无效，请重新授权")
        result = self._call("nuser/account/get", {}, cookies)
        profile = result.get("profile") or {}
        uid = profile.get("userId") or (result.get("account") or {}).get("id")
        if not _id(uid):
            raise NeteaseError("账号校验失败，请确认 MUSIC_U 未过期且对应已登录的网易云账号")
        nickname = str(profile.get("nickname") or uid)
        if cookies["MUSIC_U"] in nickname:
            nickname = str(uid)
        self._session = dict(cookies, account_uid=str(uid), account_nickname=nickname,
                             last_error="", circuit_open=False, last_sync_at=0)
        self._save()
        return self.status()

    def qr_poll(self, unikey):
        with self._lock:
            states = {800: "二维码已过期", 801: "等待扫码", 802: "已扫码，等待确认", 803: "授权成功"}
            result = self._call("login/qrcode/client/login", {"type": 1, "key": unikey}, {}, states)
            code = int(result["code"])
            if code == 803:
                self._login(result.get("_cookies", {}))
            return dict(code=code, message=states[code], status=self.status())

    def save_manual_cookie(self, music_u):
        with self._lock:
            raw = str(music_u or "").strip()
            cookies = {}
            m_u = re.search(r"(?:^|[;\s])MUSIC_U=([^;\s]+)", raw)
            if m_u:
                cookies["MUSIC_U"] = m_u.group(1).strip()
            else:
                cookies["MUSIC_U"] = raw.removeprefix("MUSIC_U=").strip()
            m_csrf = re.search(r"(?:^|[;\s])__csrf=([^;\s]+)", raw)
            if m_csrf:
                cookies["__csrf"] = m_csrf.group(1).strip()
            return self._login(cookies)

    def sync_archive_playlist(self, title, netease_song_ids, existing_playlist_id=""):
        with self._lock:
            pid = str(existing_playlist_id or "")
            state = self.status()
            if not state["configured"] or state["circuit_open"]:
                return dict(playlist_id=pid, synced_count=0, error=state["last_error"] or "尚未配置网易云账号")
            ids = list(dict.fromkeys(str(i) for i in netease_song_ids))
            if (pid and not _id(pid)) or not all(_id(i) for i in ids):
                return dict(playlist_id=pid, synced_count=0, error="歌单或曲目编号无效")
            try:
                if not pid:
                    created = self._call("playlist/create", dict(name=title, privacy=0, type="NORMAL"))
                    new_id = created.get("id") or (created.get("playlist") or {}).get("id")
                    if not _id(new_id):
                        raise NeteaseError("未返回有效歌单编号")
                    pid, current = str(new_id), set()
                else:
                    detail = self._call("v6/playlist/detail", dict(id=pid, n=1000, s=0))["playlist"]
                    if str(detail.get("id", pid)) != pid:
                        raise NeteaseError("歌单编号不一致")
                    tracks = detail.get("trackIds", detail.get("tracks"))
                    if not isinstance(tracks, list) or len(tracks) != int(detail.get("trackCount", len(tracks))):
                        raise NeteaseError("歌单曲目不完整，已停止写入")
                    current = {str(t["id"]) for t in tracks}
                    if not all(_id(i) for i in current):
                        raise NeteaseError("原歌单曲目编号无效")
                # Add first: a failed addition must not remove existing tracks.
                for op, delta in (("add", [i for i in ids if i not in current]), ("del", sorted(current - set(ids)))):
                    if delta:
                        self._call("playlist/manipulate/tracks",
                                   dict(op=op, pid=pid, trackIds=json.dumps([int(i) for i in delta]), imme="true"))
                self._session.update(last_sync_at=int(time.time()), last_error="")
                error = ""
            except NeteaseError as exc:
                error = str(exc)
            except (ValueError, KeyError, TypeError, AttributeError, requests.RequestException):
                error = "网易云响应异常，已停止同步"
            self._session["last_error"] = error
            self._save()
            return dict(playlist_id=pid, synced_count=0 if error else len(ids), error=error)
