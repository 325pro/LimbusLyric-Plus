#!/usr/bin/env python3
"""Community API. Run one loopback process behind a proxy that overwrites
X-Real-IP, strips untrusted forwarding headers and omits query tokens in logs.
Set COMMUNITY_DATA_DIR before launch. Database times are Unix seconds.
"""
import base64
import binascii
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import socket
import sqlite3
import stat
import tempfile
import threading
import time
import unicodedata
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

DATA_DIR = Path(os.environ.get("COMMUNITY_DATA_DIR", "/opt/1panel/www/sites/aiwuxian.cc/community_data"))
PREFIX = "/app/api/community"
CST = timezone(timedelta(hours=8))
MAX_BODY = 32 * 1024
MAX_AVATAR = 128 * 1024
MAX_AVATAR_BODY = 200 * 1024
MAX_COVER = 160 * 1024
MAX_DISCUSSION_IMAGE = 300 * 1024
MAX_POST_BODY = 480 * 1024
MAX_AUDIO = 12 * 1024 * 1024
MAX_AUDIO_CACHE = 64 * 1024 * 1024
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
SESSION_TTL = 30 * 86400
PLATFORMS = ("网易云音乐", "QQ音乐", "酷狗音乐")
STYLES = ("prism", "mythic", "crimson", "violet", "mint", "rose", "gold")
DEFAULT_WORDS = ["加微信赚钱", "代刷点赞", "兼职刷单", "博彩", "网络赌博", "澳门赌场", "色情", "成人视频", "傻逼", "去死吧"]
TITLES = (
    ("owner", "星穹缔造者 · 站长", "✦", "prism", "站长专属"),
    ("conductor", "巴士首席列车长", "⚡", "crimson", "带大家发现好音乐"),
    ("week1", "本周首席荐曲官", "👑", "gold", "周榜第一名"),
    ("week2", "周榜人气推手", "✨", "rose", "周榜第二、三名"),
    ("month1", "月度殿堂荐曲师", "🏆", "mythic", "月榜第一名"),
    ("month2", "月榜星辉推手", "🌟", "violet", "月榜第二、三名"),
)
LIMITS = {
    "admin_login": (10, 900),
    "avatar": (10, 3600), "audio": (60, 60),
    "captcha": (30, 600), "login": (15, 900), "password": (5, 900),
    "post": (10, 3600), "comment": (30, 3600), "like": (60, 3600), "report": (10, 3600),
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS titles(
 id INTEGER PRIMARY KEY,code TEXT UNIQUE,name TEXT NOT NULL UNIQUE,icon TEXT NOT NULL,
 style TEXT NOT NULL,description TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(
 id INTEGER PRIMARY KEY,username TEXT NOT NULL,username_norm TEXT NOT NULL UNIQUE,display_name TEXT NOT NULL,
 salt BLOB NOT NULL,password_hash BLOB NOT NULL,reg_ip TEXT NOT NULL,created_at INTEGER NOT NULL,
 is_admin INTEGER NOT NULL DEFAULT 0,banned INTEGER NOT NULL DEFAULT 0,muted_until INTEGER NOT NULL DEFAULT 0,
 avatar_ext TEXT NOT NULL DEFAULT '',avatar_ver INTEGER NOT NULL DEFAULT 0,
 current_title INTEGER REFERENCES titles(id),unread INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS registrations ON users(reg_ip,created_at);
CREATE TABLE IF NOT EXISTS user_titles(
 user_id INTEGER REFERENCES users(id),title_id INTEGER REFERENCES titles(id),granted_at INTEGER NOT NULL,
 PRIMARY KEY(user_id,title_id));
CREATE TABLE IF NOT EXISTS sessions(
 token_hash BLOB PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),expires_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS session_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS session_expiry ON sessions(expires_at);
CREATE TABLE IF NOT EXISTS rate_events(kind TEXT NOT NULL,subject TEXT NOT NULL,at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS rate_lookup ON rate_events(kind,subject,at);
CREATE INDEX IF NOT EXISTS rate_expiry ON rate_events(at);
CREATE TABLE IF NOT EXISTS login_failures(ip TEXT,username_norm TEXT,times TEXT NOT NULL,locked_until INTEGER NOT NULL,
 PRIMARY KEY(ip,username_norm));
CREATE INDEX IF NOT EXISTS failure_expiry ON login_failures(locked_until);
CREATE TABLE IF NOT EXISTS posts(
 id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),created_at INTEGER NOT NULL,
 post_type TEXT NOT NULL DEFAULT 'song' CHECK(post_type IN ('song','discussion')),
 song_title TEXT NOT NULL,artist TEXT NOT NULL,album TEXT NOT NULL,platform TEXT NOT NULL,
 tags TEXT NOT NULL,lyric_quote TEXT NOT NULL,comment TEXT NOT NULL,source_client TEXT NOT NULL,
 song_key TEXT NOT NULL,search_text TEXT NOT NULL,pinned INTEGER NOT NULL DEFAULT 0,
 cover_ext TEXT NOT NULL DEFAULT '',cover_ver INTEGER NOT NULL DEFAULT 0,
 hidden INTEGER NOT NULL DEFAULT 0,deleted INTEGER NOT NULL DEFAULT 0,
 like_count INTEGER NOT NULL DEFAULT 0 CHECK(like_count>=0),
 comment_count INTEGER NOT NULL DEFAULT 0 CHECK(comment_count>=0));
CREATE INDEX IF NOT EXISTS post_dates ON posts(created_at);
CREATE INDEX IF NOT EXISTS song_spam ON posts(user_id,song_key,created_at);
CREATE TABLE IF NOT EXISTS post_tags(post_id INTEGER REFERENCES posts(id),tag TEXT,PRIMARY KEY(post_id,tag));
CREATE TABLE IF NOT EXISTS likes(
 id INTEGER PRIMARY KEY,post_id INTEGER NOT NULL REFERENCES posts(id),user_id INTEGER NOT NULL REFERENCES users(id),
 ip TEXT NOT NULL,created_at INTEGER NOT NULL,removed_at INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS active_like ON likes(post_id,user_id) WHERE removed_at IS NULL;
CREATE INDEX IF NOT EXISTS like_origin ON likes(post_id,ip,user_id);
CREATE INDEX IF NOT EXISTS like_history ON likes(post_id,created_at);
CREATE TABLE IF NOT EXISTS comments(
 id INTEGER PRIMARY KEY,post_id INTEGER NOT NULL REFERENCES posts(id),user_id INTEGER NOT NULL REFERENCES users(id),
 content TEXT NOT NULL,created_at INTEGER NOT NULL,deleted INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS thread ON comments(post_id,id);
CREATE TABLE IF NOT EXISTS reports(
 id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),target_type TEXT NOT NULL,
 target_id INTEGER NOT NULL,reason TEXT NOT NULL,created_at INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'pending',
 UNIQUE(user_id,target_type,target_id));
CREATE TABLE IF NOT EXISTS leaderboard_awards(
 period TEXT NOT NULL,start_at INTEGER NOT NULL,end_at INTEGER NOT NULL,rank INTEGER NOT NULL,
 user_id INTEGER NOT NULL REFERENCES users(id),title_id INTEGER NOT NULL REFERENCES titles(id),
 post_id INTEGER NOT NULL REFERENCES posts(id),like_count INTEGER NOT NULL,awarded_at INTEGER NOT NULL,
 PRIMARY KEY(period,start_at,rank),UNIQUE(period,start_at,user_id));
CREATE TABLE IF NOT EXISTS audit_log(
 id INTEGER PRIMARY KEY,created_at INTEGER NOT NULL,ip TEXT NOT NULL,action TEXT NOT NULL,detail TEXT NOT NULL);
"""
AUTHORS_VIEW = """
CREATE VIEW authors AS
 SELECT u.id AS author_id,u.username,u.display_name,u.is_admin,u.avatar_ext,u.avatar_ver,t.id AS title_id,t.name AS title_name,
 t.icon AS title_icon,t.style AS title_style FROM users u LEFT JOIN titles t ON t.id=u.current_title;
"""
POST_CARDS_VIEW = """
CREATE VIEW post_cards AS
 SELECT p.id,p.post_type,p.song_key,p.song_title,p.artist,p.album,p.platform,p.tags,p.lyric_quote,p.comment,p.source_client,p.cover_ext,p.cover_ver,
 p.created_at,p.pinned,p.like_count,p.comment_count,a.* FROM posts p JOIN authors a ON a.author_id=p.user_id
 WHERE p.hidden=0 AND p.deleted=0;
"""


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def require(condition, message="参数不正确", status=400):
    if not condition:
        raise Problem(message, status)


def field(data, key, lo, hi, default=""):
    value = data.get(key, default)
    require(isinstance(value, str), f"{key} 必须是文本")
    value = value.strip()
    require(lo <= len(value) <= hi, f"{key} 长度应为 {lo} 至 {hi} 个字符")
    require(not any(unicodedata.category(c) in ("Cc", "Cs") and c not in "\n\r\t" for c in value),
            "文本含无效字符")
    return value


def number(value, low=1, high=2**63 - 1):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value):
        value = int(value)
    require(type(value) is int and low <= value <= high, "编号或数值超出范围")
    return value


def pagination(q):
    page = number(q.get("page", 1), 1, 100000)
    limit = number(q.get("limit", 20), 1, 50)
    return page, limit, (page - 1) * limit


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


def compact(text):
    return "".join(c for c in normalize(text) if c.isalnum())


def username(data):
    name = field(data, "username", 2, 20)
    require(re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9_-]+", name), "用户名仅支持中文、英文字母、数字、下划线和短横线")
    return name


def password(data, key):
    value = data.get(key)
    require(isinstance(value, str) and 8 <= len(value) <= 64 and
            any(c.isalpha() for c in value) and any(c.isdigit() for c in value),
            "密码需为 8 至 64 位，并同时包含字母和数字")
    return value


KDF_SLOTS = threading.BoundedSemaphore(4)


def derive(value, salt):
    require(KDF_SLOTS.acquire(timeout=2), "登录繁忙，请稍后重试", 503)
    try:
        return hashlib.scrypt(value.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    finally:
        KDF_SLOTS.release()


def digest(value):
    return hashlib.sha256(value.encode()).digest()


def period_bounds(period, now, previous=False):
    local = datetime.fromtimestamp(now, CST).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        start = local - timedelta(days=local.weekday())
        end = start + timedelta(days=7)
        if previous:
            start, end = start - timedelta(days=7), start
    else:
        require(period == "month", "请选择周榜或月榜")
        start = local.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1)
        if previous:
            start, end = (start - timedelta(days=1)).replace(day=1), start
    return int(start.timestamp()), int(end.timestamp())


# Path-only SVG, with no embedded answer string, remote fonts or scripts.
GLYPHS = {
    "2": (14,17,1,2,4,8,31), "3": (30,1,1,14,1,1,30), "4": (2,6,10,18,31,2,2),
    "5": (31,16,16,30,1,1,30), "6": (14,16,16,30,17,17,14), "7": (31,1,2,4,8,8,8),
    "8": (14,17,17,14,17,17,14), "9": (14,17,17,15,1,1,14), "A": (14,17,17,31,17,17,17),
    "C": (15,16,16,16,16,16,15), "E": (31,16,16,30,16,16,31), "F": (31,16,16,30,16,16,16),
    "H": (17,17,17,31,17,17,17), "K": (17,18,20,24,20,18,17), "M": (17,27,21,21,17,17,17),
    "N": (17,25,21,19,17,17,17), "P": (30,17,17,30,16,16,16), "T": (31,4,4,4,4,4,4),
    "X": (17,17,10,4,10,17,17), "Y": (17,17,10,4,4,4,4),
}


def make_code():
    return "".join(secrets.choice(tuple(GLYPHS)) for _ in range(4))


def captcha_svg(code):
    rnd = secrets.randbelow
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="164" height="56" viewBox="0 0 164 56">',
             '<rect width="164" height="56" rx="10" fill="#241c30"/>']
    for _ in range(60):
        parts.append(f'<circle cx="{rnd(164)}" cy="{rnd(56)}" r="1" fill="#997999"/>')
    for i, char in enumerate(code):
        path = "".join(f"M{x*5} {y*5}h5v5h-5z" for y, row in enumerate(GLYPHS[char])
                       for x in range(5) if row & (16 >> x))
        colour = secrets.choice(("#ffccbb", "#b6f8df", "#f7dcff"))
        parts.append(f'<path fill="{colour}" transform="translate({10+i*38+rnd(5)} {8+rnd(6)}) '
                     f'rotate({rnd(23)-11} 12 17)" d="{path}"/>')
    for _ in range(4):
        parts.append(f'<path d="M0 {rnd(56)} Q75 {rnd(80)} 164 {rnd(56)}" stroke="#cf91aa" '
                     'opacity=".55" fill="none"/>')
    return "".join(parts) + "</svg>"


class Captchas:
    def __init__(self):
        self.lock = threading.Lock()
        self.items = OrderedDict()

    def issue(self, now):
        code, key = make_code(), secrets.token_urlsafe(24)
        with self.lock:
            while self.items and (len(self.items) >= 2000 or next(iter(self.items.values()))[0] <= now):
                self.items.popitem(last=False)
            self.items[key] = (now + 180, digest(code))
        return dict(captcha_id=key, svg=captcha_svg(code), expires_in=180)

    def consume(self, data, now):
        key = field(data, "captcha_id", 1, 100)
        with self.lock:
            item = self.items.pop(key, None)
        code = field(data, "captcha_code", 0, 32).upper()
        require(item and item[0] > now and secrets.compare_digest(item[1], digest(code)), "验证码错误或已过期，请刷新")


def admin_secret(path):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w", encoding="ascii") as out:
            out.write(secrets.token_urlsafe(32) + "\n")
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("管理员密钥文件不安全")
    os.chmod(path, 0o600)
    value = path.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", value):
        raise RuntimeError("管理员密钥文件损坏")
    return value


def avatar_url(row, uid):
    if row["avatar_ext"] not in IMAGE_TYPES:
        return ""
    return f"{PREFIX}/avatar/{uid}?v={int(row['avatar_ver'])}"


def cover_url(row):
    if row["cover_ext"] not in IMAGE_TYPES:
        return ""
    return f"{PREFIX}/cover/{row['id']}?v={int(row['cover_ver'])}"


def image_type(raw):
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    return ""


def decode_image(value, limit, label):
    require(isinstance(value, str) and value, f"请选择{label}图片")
    message = f"仅支持 PNG / JPG / WebP {label}图片"
    too_large = f"{label}图片不能超过 {limit // 1024} KB"
    prefix = re.match(r"data:image/(png|jpeg|jpg|webp);base64,", value, re.I)
    if prefix:
        value = value[prefix.end():]
    require(len(value) <= 4 * ((limit + 2) // 3), too_large)
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        raise Problem(message) from None
    require(len(raw) <= limit, too_large)
    ext = image_type(raw)
    require(ext and (not prefix or prefix[1].lower().replace("jpeg", "jpg") == ext), message)
    return ext, raw


def media_directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or path.is_junction():
        raise OSError("不允许使用链接作为媒体目录")
    if os.name != "nt":
        path.chmod(0o700)
    return path


def image_file(root, kind, ident, ext):
    require(kind in ("u", "p") and ext in IMAGE_TYPES and type(ident) is int and ident > 0, "图片不存在", 404)
    require(root.is_dir() and not root.is_symlink() and not root.is_junction(), "图片目录不可用", 404)
    return root / f"{kind}_{ident}.{ext}"


def read_image(root, kind, ident, ext, post_type="song"):
    path = image_file(root, kind, ident, ext)
    limit = MAX_AVATAR if kind == "u" else (MAX_DISCUSSION_IMAGE if post_type == "discussion" else MAX_COVER)
    try:
        before = path.lstat()
        require(stat.S_ISREG(before.st_mode), "图片不存在", 404)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as src:
            opened = os.fstat(src.fileno())
            require(stat.S_ISREG(opened.st_mode) and os.path.samestat(before, opened), "图片不存在", 404)
            raw = src.read(limit + 1)
    except OSError:
        raise Problem("图片不存在", 404) from None
    require(len(raw) <= limit and image_type(raw) == ext, "图片不存在", 404)
    return raw, IMAGE_TYPES[ext]


def write_media(target, raw):
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".media-")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)


def set_avatar(db, root, uid, now, image=None):
    # The database write transaction serializes all changes, including moderator resets.
    ext = ""
    if image:
        ext, raw = image
        write_media(image_file(root, "u", uid, ext), raw)
    for old in IMAGE_TYPES:
        if old != ext:
            image_file(root, "u", uid, old).unlink(missing_ok=True)
    if ext:
        db.execute("UPDATE users SET avatar_ext=?,avatar_ver=max(avatar_ver+1,?) WHERE id=?", (ext, now, uid))
    else:
        db.execute("UPDATE users SET avatar_ext='',avatar_ver=0 WHERE id=?", (uid,))


def author(row):
    title = None
    if row["title_id"] is not None:
        title = dict(id=row["title_id"], name=row["title_name"], icon=row["title_icon"], style=row["title_style"])
    return dict(id=row["author_id"], username=row["username"], display_name=row["display_name"],
                is_admin=bool(row["is_admin"]), title=title, avatar_url=avatar_url(row, row["author_id"]))


def card(row):
    result = dict(row)
    result.pop("song_key", None)
    result["cover_url"] = cover_url(row)
    if result["post_type"] == "discussion":
        result.update(title=result["song_title"], content=result["comment"], image_url=result["cover_url"])
    del result["cover_ext"], result["cover_ver"]
    result["author"] = author(row)
    for key in ("author_id", "username", "display_name", "is_admin", "avatar_ext", "avatar_ver",
                "title_id", "title_name", "title_icon", "title_style"):
        del result[key]
    result["tags"] = json.loads(result["tags"])
    result["pinned"] = bool(result["pinned"])
    result["liked"] = bool(result.get("liked"))
    return result


def one(db, sql, args=()):
    return db.execute(sql, args).fetchone()


def words(db):
    return json.loads(one(db, "SELECT value FROM settings WHERE key=?", ("blocked_words",))[0])


def moderate(db, *texts):
    blocked = [compact(w) for w in words(db)]
    for text in texts:
        flat = compact(text)
        require(not any(word in flat for word in blocked), "内容包含违禁词，请修改后再提交")
        link = "".join(c for c in normalize(text) if not c.isspace() and unicodedata.category(c) != "Cf")
        require(not re.search(r"(?:https?|ftp):|www\.|[a-z0-9-]\.(?:com|cn|net|org|vip|xyz|io|cc|top|link|app|me)(?![a-z])"
                              r"|(?:\d{1,3}\.){3}\d{1,3}(?:[:/]|$)", link), "请勿发布外链或广告")


def notify(db, uid):
    db.execute("UPDATE users SET unread=unread+1 WHERE id=?", (uid,))


def grant(db, uid, tid, now, equip):
    inserted = db.execute("INSERT OR IGNORE INTO user_titles(user_id,title_id,granted_at) VALUES(?,?,?)",
                          (uid, tid, now)).rowcount
    if inserted:
        notify(db, uid)
    if equip:
        db.execute("UPDATE users SET current_title=? WHERE id=?", (tid, uid))


def require_user(db, token, now):
    row = one(db, """SELECT u.* FROM users u JOIN sessions s ON s.user_id=u.id
                     WHERE s.token_hash=? AND s.expires_at>?""", (digest(token), now)) if token else None
    require(row, "请先登录，或重新登录已过期的账号", 401)
    require(not row["banned"], "账号已封禁", 403)
    return row


def profile(db, uid):
    row = one(db, """SELECT a.*,u.muted_until,u.unread,u.created_at FROM authors a
                     JOIN users u ON a.author_id=u.id WHERE u.id=?""", (uid,))
    user = author(row)
    user.update(muted_until=row["muted_until"], created_at=row["created_at"])
    titles = [dict(t) for t in db.execute("""SELECT t.id,t.name,t.icon,t.style,t.description,ut.granted_at
               FROM user_titles ut JOIN titles t ON t.id=ut.title_id WHERE ut.user_id=?
               ORDER BY ut.granted_at DESC,t.id""", (uid,))]
    stats = one(db, """SELECT count(*) AS posts,coalesce(sum(like_count),0) AS likes,
            (SELECT count(*) FROM comments c JOIN post_cards p ON p.id=c.post_id
             WHERE c.user_id=? AND c.deleted=0) AS comments FROM post_cards WHERE author_id=?""", (uid, uid))
    return dict(user=user, titles=titles, current_title=user["title"], unread=row["unread"], stats=dict(stats))


def issue_session(db, uid, now):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
    db.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
               (digest(token), uid, now + SESSION_TTL))
    return dict(token=token, expires_in=SESSION_TTL, **profile(db, uid))


def throttle(db, kind, subject, now):
    limit, window = LIMITS[kind]
    db.execute("DELETE FROM rate_events WHERE at<=?", (now - 3600,))
    used = one(db, "SELECT count(*) FROM rate_events WHERE kind=? AND subject=? AND at>?",
               (kind, subject, now - window))[0]
    require(used < limit, "操作过于频繁，请稍后再试", 429)
    db.execute("INSERT INTO rate_events(kind,subject,at) VALUES(?,?,?)", (kind, subject, now))


AUDIO_MISSING = "暂未找到该曲在线音源"


@dataclass(frozen=True)
class AudioFile:
    path: Path
    mime: str
    source: str

    @contextmanager
    def open(self):
        # Serve only bounded regular files, never symlinks, devices or named pipes.
        path = self.path
        root = path.parent
        require(not root.is_symlink() and not root.is_junction(), AUDIO_MISSING, 404)
        try:
            before = path.lstat()
            require(stat.S_ISREG(before.st_mode), AUDIO_MISSING, 404)
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            stream = os.fdopen(os.open(path, flags), "rb")
        except OSError:
            raise Problem(AUDIO_MISSING, 404) from None
        with stream:
            info = os.fstat(stream.fileno())
            require(os.path.samestat(before, info) and 0 < info.st_size <= MAX_AUDIO, AUDIO_MISSING, 404)
            yield stream, info.st_size


def audio_range(header, size):
    """One inclusive HTTP byte range, including open-ended and suffix requests."""
    match = re.fullmatch(r"bytes=([0-9]{0,19})-([0-9]{0,19})", header.strip(), re.I)
    if not match or not (match[1] or match[2]):
        return None
    if not match[1]:
        start, end = max(0, size - int(match[2])), size - 1
    else:
        start = int(match[1])
        end = min(int(match[2]), size - 1) if match[2] else size - 1
    return (start, end) if start <= end else None


class AudioStore:
    """Only operator-authorized files or library bytes. No URLs from posts or clients."""

    def __init__(self, root, clock):
        self.library = media_directory(root / "authorized_audio")
        self.cache = media_directory(root / "audio_cache")
        self.clock = clock
        self.metadata = OrderedDict()
        self.lock = threading.Lock()
        self.lanes = [threading.Lock() for _ in range(8)]
        self._trim(0)

    def _trim(self, incoming):
        files = []
        for path in self.cache.glob("*.audio"):
            if re.fullmatch(r"[0-9a-f]{64}\.audio", path.name):
                info = path.lstat()
                if stat.S_ISREG(info.st_mode):
                    files.append((info.st_mtime_ns, path, info.st_size))
        used = sum(s for _, _, s in files)
        for _, path, size in sorted(files):
            if used + incoming <= MAX_AUDIO_CACHE:
                break
            try:
                path.unlink(missing_ok=True)
            except PermissionError:  # A Windows client may still be streaming it.
                continue
            used -= size
        return used + incoming <= MAX_AUDIO_CACHE

    def resolve(self, pid, title, artist, resolver):
        # Operator-authorized files on disk always take priority; removal revokes immediately.
        for ext, mime in (("mp3", "audio/mpeg"), ("m4a", "audio/mp4"), ("mp4", "audio/mp4")):
            path = self.library / f"p_{pid}.{ext}"
            if path.is_file():
                return AudioFile(path, mime, "local")
        if resolver is None:
            return None

        key = digest(str(pid) + "\0" + normalize(title) + "\0" + normalize(artist)).hex()
        # Serialize misses for this post without holding SQLite or the cache lock.
        with self.lanes[int(key[:2], 16) % len(self.lanes)]:
            with self.lock:
                item = self.metadata.get(key)
                if item and item[0] > self.clock():
                    audio = item[1]
                    if audio is None or audio.path.is_file():
                        self.metadata.move_to_end(key)
                        if audio:
                            try:
                                os.utime(audio.path, follow_symlinks=False)
                            except (OSError, NotImplementedError):
                                pass  # Missing mtime support must not break playback.
                        return audio
            audio = None
            try:
                # Trusted library callback: (bytes, MIME type, source label) or None.
                result = resolver(title, artist)
            except Exception:
                # Library failures get the same bounded retry delay as an unavailable track.
                result = None
            try:
                if result is not None:
                    raw, mime, source = result
                    if (isinstance(raw, bytes) and 0 < len(raw) <= MAX_AUDIO
                            and mime in ("audio/mpeg", "audio/mp4")
                            and isinstance(source, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", source)):
                        path = self.cache / (key + ".audio")
                        with self.lock:
                            if self._trim(len(raw)):
                                write_media(path, raw)
                                audio = AudioFile(path, mime, source)
            except (OSError, ValueError, TypeError):
                audio = None
            with self.lock:
                self.metadata[key] = (self.clock() + (21600 if audio else 300), audio)
                self.metadata.move_to_end(key)
                while len(self.metadata) > 1024:
                    self.metadata.popitem(last=False)
            return audio


def audio_post(db, pid):
    post = one(db, """SELECT song_title,artist FROM posts
                      WHERE id=? AND hidden=0 AND deleted=0 AND post_type='song'""", (pid,))
    require(post, "歌曲不存在或已隐藏", 404)
    return post


class CommunityDB(sqlite3.Connection):
    """One connection per request. Keep file cleanup scoped to its SQLite transaction."""
    covers: Path
    created_cover: Path | None = None
    deleted_post: int | None = None


class Community:
    def __init__(self, data_dir=None, clock=time.time, audio_resolver=None):
        self.clock = clock
        root = Path(data_dir or os.environ.get("COMMUNITY_DATA_DIR", DATA_DIR))
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.admin_token = admin_secret(root / "admin_token.txt")
        self.admin_cookie_value = hmac.new(
            self.admin_token.encode(), b"limbus_admin_cookie_v1", hashlib.sha256
        ).hexdigest()
        self.path = root / "community.db"
        self.avatars = media_directory(root.resolve() / "avatars")
        self.covers = media_directory(root.resolve() / "covers")
        self.audio_resolver = audio_resolver
        self.audio = AudioStore(root.resolve(), clock)
        self.captchas = Captchas()
        self.dummy_salt = secrets.token_bytes(16)
        db = self.connect()
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            os.chmod(self.path, 0o600)
        finally:
            db.close()
        with self.transaction(True) as db:
            columns = {row["name"] for row in db.execute("PRAGMA table_info(users)")}
            if "avatar_ext" not in columns:
                db.execute("ALTER TABLE users ADD COLUMN avatar_ext TEXT NOT NULL DEFAULT ''")
            if "avatar_ver" not in columns:
                db.execute("ALTER TABLE users ADD COLUMN avatar_ver INTEGER NOT NULL DEFAULT 0")
            posts = {row["name"] for row in db.execute("PRAGMA table_info(posts)")}
            if "post_type" not in posts:
                db.execute("""ALTER TABLE posts ADD COLUMN post_type TEXT NOT NULL DEFAULT 'song'
                              CHECK(post_type IN ('song','discussion'))""")
            if "cover_ext" not in posts:
                db.execute("ALTER TABLE posts ADD COLUMN cover_ext TEXT NOT NULL DEFAULT ''")
            if "cover_ver" not in posts:
                db.execute("ALTER TABLE posts ADD COLUMN cover_ver INTEGER NOT NULL DEFAULT 0")
            db.execute("DROP VIEW IF EXISTS post_cards")
            db.execute("DROP VIEW IF EXISTS authors")
            db.execute(AUTHORS_VIEW)
            db.execute(POST_CARDS_VIEW)
            db.executemany("INSERT OR IGNORE INTO titles(code,name,icon,style,description) VALUES(?,?,?,?,?)", TITLES)
            db.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)",
                       ("blocked_words", json.dumps(DEFAULT_WORDS, ensure_ascii=False)))
            settle(db, int(self.clock()))

    def connect(self):
        db = sqlite3.connect(self.path, isolation_level=None, factory=CommunityDB)
        db.covers = self.covers
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def transaction(self, write=False):
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            # Clean a failed insert before releasing its write lock (the id may be reused).
            if db.created_cover is not None:
                db.created_cover.unlink(missing_ok=True)
            raise
        else:
            # A failed moderation action must leave the original cover intact.
            if db.deleted_post is not None:
                for ext in IMAGE_TYPES:
                    image_file(db.covers, "p", db.deleted_post, ext).unlink(missing_ok=True)
        finally:
            db.close()

    def register(self, data, ip, now):
        self.captchas.consume(data, now)
        name = username(data)
        display = field(data, "display_name", 1, 24, name)
        secret = password(data, "password")

        def check(db):
            count = one(db, "SELECT count(*) FROM users WHERE reg_ip=? AND created_at>?", (ip, now - 86400))[0]
            require(count < 3, "同一网络 24 小时内最多注册 3 个账号", 429)
            require(not one(db, "SELECT 1 FROM users WHERE username_norm=?", (name.casefold(),)), "用户名已被使用", 409)
            moderate(db, name, display)

        with self.transaction() as db:
            check(db)
        salt = secrets.token_bytes(16)
        hashed = derive(secret, salt)
        with self.transaction(True) as db:
            check(db)
            uid = db.execute("""INSERT INTO users(username,username_norm,display_name,salt,password_hash,reg_ip,created_at)
                              VALUES(?,?,?,?,?,?,?)""", (name, name.casefold(), display, salt, hashed, ip, now)).lastrowid
            return issue_session(db, uid, now)

    def login(self, data, ip, now):
        with self.transaction(True) as db:
            throttle(db, "login", ip, now)
            db.execute("DELETE FROM login_failures WHERE locked_until<?", (now - 900,))
        name = username(data).casefold()
        secret = data.get("password")
        require(isinstance(secret, str) and len(secret) <= 64, "用户名或密码错误", 401)

        def failures(db):
            rec = one(db, "SELECT * FROM login_failures WHERE ip=? AND username_norm=?", (ip, name))
            require(not rec or rec["locked_until"] <= now, "登录已锁定，请在 15 分钟后重试", 429)
            return [t for t in json.loads(rec["times"]) if t > now - 900] if rec else []

        with self.transaction() as db:
            failures(db)
            row = one(db, "SELECT * FROM users WHERE username_norm=?", (name,))
        actual = derive(secret, row["salt"] if row else self.dummy_salt)
        valid = hmac.compare_digest(actual, row["password_hash"] if row else bytes(32))
        with self.transaction(True) as db:
            attempts = failures(db)
            if row and valid:
                fresh = one(db, "SELECT * FROM users WHERE id=?", (row["id"],))
                require(hmac.compare_digest(fresh["password_hash"], actual), "密码已变更，请重新登录", 401)
                require(not fresh["banned"], "账号已封禁", 403)
                db.execute("DELETE FROM login_failures WHERE ip=? AND username_norm=?", (ip, name))
                return issue_session(db, row["id"], now)
            attempts.append(now)
            locked = len(attempts) >= 5
            db.execute("INSERT OR REPLACE INTO login_failures(ip,username_norm,times,locked_until) VALUES(?,?,?,?)",
                       (ip, name, json.dumps(attempts), now + 900 if locked else now))
        # Commit failed attempts before returning an error.
        if locked:
            raise Problem("连续 5 次登录失败，已锁定 15 分钟", 429)
        raise Problem("用户名或密码错误", 401)

    def change_password(self, data, token, now):
        with self.transaction(True) as db:
            user = require_user(db, token, now)
            throttle(db, "password", str(user["id"]), now)
        previous = data.get("old_password")
        require(isinstance(previous, str) and len(previous) <= 64, "原密码不正确")
        new = password(data, "new_password")
        require(hmac.compare_digest(derive(previous, user["salt"]), user["password_hash"]), "原密码不正确", 403)
        salt = secrets.token_bytes(16)
        hashed = derive(new, salt)
        with self.transaction(True) as db:
            fresh = require_user(db, token, now)
            require(hmac.compare_digest(fresh["password_hash"], user["password_hash"]), "密码已变更，请重试", 409)
            db.execute("UPDATE users SET salt=?,password_hash=? WHERE id=?", (salt, hashed, user["id"]))
            db.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (user["id"], digest(token)))
        return {}

    def valid_admin_token(self, value):
        return isinstance(value, str) and secrets.compare_digest(value.encode(), self.admin_token.encode())

    def dispatch(self, method, path, q, data, ip, token, admin, *, cookie_admin=False):
        now = int(self.clock())
        if method == "POST" and path == "/admin/login":
            # Commit the attempt before checking the secret so a 403 cannot undo it.
            with self.transaction(True) as db:
                throttle(db, "admin_login", ip, now)
            require(self.valid_admin_token(data.get("token")), "管理口令不正确", 403)
            return {}
        if method == "POST" and path == "/admin/logout":
            return {}
        admin_cover = re.fullmatch(r"/admin/cover/([0-9]+)", path)
        if path in ("/admin", "/admin/data", "/admin/action") or admin_cover:
            if admin is None and not cookie_admin and method == "GET" and path == "/admin":
                return render_admin_login()
            require(cookie_admin if admin is None else self.valid_admin_token(admin), "无管理权限", 403)
            if method == "GET" and admin_cover:
                pid = number(admin_cover[1])
                with self.transaction() as db:
                    row = one(db, "SELECT cover_ext,post_type FROM posts WHERE id=? AND deleted=0", (pid,))
                    require(row and row["cover_ext"], "封面不存在", 404)
                    return read_image(self.covers, "p", pid, row["cover_ext"], row["post_type"])
            if method == "GET" and path == "/admin":
                return render_admin()
            if method == "GET" and path == "/admin/data":
                with self.transaction() as db:
                    return admin_data(db, q)
            if method == "POST" and path == "/admin/action":
                with self.transaction(True) as db:
                    return admin_action(db, data, ip, now, self.avatars)
            raise Problem("不支持的管理操作", 405)
        if method == "GET" and path.startswith("/avatar/"):
            uid = number(path.removeprefix("/avatar/"))
            with self.transaction() as db:
                row = one(db, "SELECT avatar_ext FROM users WHERE id=?", (uid,))
                require(row and row["avatar_ext"], "头像不存在", 404)
                return read_image(self.avatars, "u", uid, row["avatar_ext"])
        if method == "GET" and path.startswith("/cover/"):
            pid = number(path.removeprefix("/cover/"))
            with self.transaction() as db:
                row = one(db, "SELECT cover_ext,post_type FROM posts WHERE id=? AND hidden=0 AND deleted=0", (pid,))
                require(row and row["cover_ext"], "封面不存在", 404)
                return read_image(self.covers, "p", pid, row["cover_ext"], row["post_type"])
        if method == "GET" and path == "/captcha":
            with self.transaction(True) as db:
                throttle(db, "captcha", ip, now)
            return self.captchas.issue(now)
        if method == "POST":
            if path == "/auth/register":
                return self.register(data, ip, now)
            if path == "/auth/login":
                return self.login(data, ip, now)
            if path == "/auth/password":
                return self.change_password(data, token, now)
        if method == "GET" and q.get("audio") == "1" and (match := re.fullmatch(r"/posts/([0-9]+)", path)):
            pid = number(match[1])
            with self.transaction(True) as db:
                throttle(db, "audio", ip, now)
            with self.transaction() as db:
                post = audio_post(db, pid)
            audio = self.audio.resolve(pid, post["song_title"], post["artist"], self.audio_resolver)
            require(audio, AUDIO_MISSING, 404)
            # Moderation can hide or delete a post while the library is resolving it.
            with self.transaction() as db:
                audio_post(db, pid)
            return audio
        if method == "GET" and path == "/leaderboard":
            with self.transaction(True) as db:
                settle(db, now)
            with self.transaction() as db:
                board = leaderboard(db, q.get("period", "week"), now, token)
            fmt = q.get("format", "json")
            if fmt in ("txt", "m3u"):
                return export_playlist(board["playlist"], fmt)
            return board

        with self.transaction(method != "GET") as db:
            if path.startswith("/posts") and method == "GET":
                viewer = require_user(db, token, now)["id"] if token else 0
                if path == "/posts":
                    return list_posts(db, q, viewer, now)
                match = re.fullmatch(r"/posts/([0-9]+)/comments", path)
                if match:
                    return list_comments(db, number(match[1]), q)
            user = require_user(db, token, now)
            uid = user["id"]
            if method == "GET" and path == "/me":
                return profile(db, uid)
            if path == "/me/avatar" and method in ("POST", "DELETE"):
                image = None
                if method == "POST":
                    throttle(db, "avatar", str(uid), now)
                    image = decode_image(data.get("image_b64"), MAX_AVATAR, "头像")
                set_avatar(db, self.avatars, uid, now, image)
                return profile(db, uid)
            if method == "POST":
                if path == "/auth/logout":
                    db.execute("DELETE FROM sessions WHERE token_hash=?", (digest(token),))
                    return {}
                if path == "/me/read":
                    db.execute("UPDATE users SET unread=0 WHERE id=?", (uid,))
                    return {}
                if path == "/me/title":
                    require("title_id" in data)
                    tid = data["title_id"]
                    if tid is not None:
                        tid = number(tid)
                        require(one(db, "SELECT 1 FROM user_titles WHERE user_id=? AND title_id=?", (uid, tid)),
                                "尚未解锁此头衔", 403)
                    db.execute("UPDATE users SET current_title=? WHERE id=?", (tid, uid))
                    return profile(db, uid)
                if path == "/reports":
                    throttle(db, "report", str(uid), now)
                    return report(db, data, uid, now)
                require(user["muted_until"] <= now, "账号正在禁言中", 403)
                if path == "/posts":
                    throttle(db, "post", str(uid), now)
                    return create_post(db, data, uid, now)
                match = re.fullmatch(r"/posts/([0-9]+)/(like|comments)", path)
                if match:
                    pid = number(match[1])
                    owner = visible_post(db, pid)
                    if match[2] == "like":
                        throttle(db, "like", str(uid), now)
                        return toggle_like(db, pid, owner, uid, ip, now)
                    throttle(db, "comment", str(uid), now)
                    content = field(data, "content", 2, 400, data.get("comment", ""))
                    moderate(db, content)
                    cid = db.execute("INSERT INTO comments(post_id,user_id,content,created_at) VALUES(?,?,?,?)",
                                     (pid, uid, content, now)).lastrowid
                    db.execute("UPDATE posts SET comment_count=comment_count+1 WHERE id=?", (pid,))
                    if owner != uid:
                        notify(db, owner)
                    return {"id": cid}
            if method == "DELETE":
                match = re.fullmatch(r"/(posts|comments)/([0-9]+)", path)
                if match:
                    kind = "post" if match[1] == "posts" else "comment"
                    target = number(match[2])
                    remove_content(db, kind, target, None if user["is_admin"] else uid)
                    if user["is_admin"]:
                        audit(db, now, ip, "delete_" + kind, {"id": target, "moderator": uid})
                    return {}
        raise Problem("接口不存在", 404)


def visible_post(db, pid):
    row = one(db, "SELECT user_id FROM posts WHERE id=? AND hidden=0 AND deleted=0", (pid,))
    require(row, "帖子不存在或已隐藏", 404)
    return row[0]


def create_post(db, data, uid, now):
    post_type = str(data.get("post_type") or "song").strip()
    require(post_type in ("song", "discussion"), "未知帖子类型")
    client = field(data, "source_client", 1, 10, "web")
    require(client in ("web", "pc", "android"), "不支持的平台或客户端")
    if post_type == "discussion":
        title = field(data, "title", 2, 80, data.get("song_title", ""))
        comment = field(data, "content", 4, 2000, data.get("comment", ""))
        artist = album = platform = quote = ""
        key = "disc:" + (compact(title) or normalize(title))
        duplicate = "30 分钟内请勿重复发布同标题帖子"
        value = data.get("image_b64", data.get("cover_b64"))
        limit, label = MAX_DISCUSSION_IMAGE, "配图"
    else:
        title = field(data, "song_title", 1, 80)
        artist = field(data, "artist", 0, 80)
        album = field(data, "album", 0, 80)
        platform = field(data, "platform", 1, 20)
        require(platform in PLATFORMS, "不支持的平台或客户端")
        quote = field(data, "lyric_quote", 0, 180)
        comment = field(data, "comment", 4, 1000)
        key = compact(title + artist) or normalize(title)
        duplicate = "30 分钟内请勿重复推荐同一首歌"
        value = data.get("cover_b64")
        limit, label = MAX_COVER, "封面"
    tags = data.get("tags", [])
    require(isinstance(tags, list) and len(tags) <= 3, "最多添加 3 个标签")
    tags = [field({"tag": t}, "tag", 1, 16) for t in tags]
    require(len(set(map(normalize, tags))) == len(tags), "标签重复")
    moderate(db, title, artist, album, quote, comment, *tags)
    require(not one(db, "SELECT 1 FROM posts WHERE user_id=? AND song_key=? AND created_at>?",
                    (uid, key, now - 1800)), duplicate, 409)
    search = normalize(" ".join([title, artist, album, quote, comment, *tags]))
    cover = decode_image(value, limit, label) if value not in (None, "") else None
    pid = db.execute("""INSERT INTO posts(user_id,created_at,post_type,song_title,artist,album,platform,tags,
                      lyric_quote,comment,source_client,song_key,search_text) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (uid, now, post_type, title, artist, album, platform, json.dumps(tags, ensure_ascii=False),
                      quote, comment, client, key, search)).lastrowid
    if cover:
        ext, raw = cover
        path = image_file(db.covers, "p", pid, ext)
        write_media(path, raw)
        db.created_cover = path
        db.execute("UPDATE posts SET cover_ext=?,cover_ver=? WHERE id=?", (ext, now, pid))
    db.executemany("INSERT INTO post_tags(post_id,tag) VALUES(?,?)", [(pid, normalize(t)) for t in tags])
    return {"id": pid}


def list_posts(db, q, viewer, now):
    page, limit, offset = pagination(q)
    post_type = q.get("post_type", "song")
    require(post_type in ("song", "discussion", "all"), "未知帖子类型")
    tab = q.get("tab", "latest")
    if tab in ("week", "month"):
        require(post_type != "discussion", "讨论帖仅支持最新或热门排序")
        post_type = "song"
    require(tab in ("latest", "hot", "week", "month"), "未知排序")
    start, end = period_bounds(tab, now) if tab in ("week", "month") else (0, 2**63-1)
    search = normalize(field(q, "q", 0, 100))
    tag = normalize(field(q, "tag", 0, 16))
    rows = db.execute("""SELECT c.*,EXISTS(SELECT 1 FROM likes l WHERE l.post_id=c.id AND l.user_id=?
            AND removed_at IS NULL) AS liked FROM post_cards c JOIN posts p ON p.id=c.id
            WHERE (?='all' OR c.post_type=?) AND c.created_at>=? AND c.created_at<? AND instr(p.search_text,?)>0
            AND (?='' OR EXISTS(SELECT 1 FROM post_tags t WHERE t.post_id=c.id AND t.tag=?))
            ORDER BY c.pinned DESC,CASE WHEN ? THEN c.like_count ELSE 0 END DESC,c.created_at DESC,c.id DESC
            LIMIT ? OFFSET ?""", (viewer, post_type, post_type, start, end, search, tag, tag,
                                   tab != "latest", limit + 1, offset)).fetchall()
    return dict(posts=[card(r) for r in rows[:limit]], page=page, limit=limit, has_more=len(rows) > limit)


def list_comments(db, pid, q):
    visible_post(db, pid)
    page, limit, offset = pagination(q)
    rows = db.execute("""SELECT c.id,c.content,c.created_at,a.* FROM comments c JOIN authors a ON a.author_id=c.user_id
                   WHERE c.post_id=? AND c.deleted=0 ORDER BY c.id LIMIT ? OFFSET ?""",
                      (pid, limit + 1, offset)).fetchall()
    return dict(comments=[dict(id=r["id"], content=r["content"], created_at=r["created_at"], author=author(r))
                          for r in rows[:limit]], page=page, limit=limit, has_more=len(rows) > limit)


def toggle_like(db, pid, owner, uid, ip, now):
    require(owner != uid, "不能给自己的帖子点赞")
    removed = db.execute("UPDATE likes SET removed_at=? WHERE post_id=? AND user_id=? AND removed_at IS NULL",
                         (now, pid, uid)).rowcount
    if not removed:
        # Retain the origin even after an unlike. Rotating accounts cannot reset this cap.
        others = one(db, "SELECT count(DISTINCT user_id) FROM likes WHERE post_id=? AND ip=? AND user_id<>?",
                     (pid, ip, uid))[0]
        require(others < 2, "同一网络下最多两个账号可为此帖点赞", 429)
        db.execute("INSERT INTO likes(post_id,user_id,ip,created_at) VALUES(?,?,?,?)", (pid, uid, ip, now))
        notify(db, owner)
    db.execute("UPDATE posts SET like_count=like_count+? WHERE id=?", (-1 if removed else 1, pid))
    return dict(liked=not removed, like_count=one(db, "SELECT like_count FROM posts WHERE id=?", (pid,))[0])


def report(db, data, uid, now):
    kind = data.get("target_type")
    target = number(data.get("target_id"))
    reason = field(data, "reason", 2, 200)
    require(kind in ("post", "comment"))
    if kind == "post":
        visible_post(db, target)
    else:
        row = one(db, "SELECT post_id FROM comments WHERE id=? AND deleted=0", (target,))
        require(row, "评论不存在", 404)
        visible_post(db, row[0])
    saved = db.execute("""INSERT OR IGNORE INTO reports(user_id,target_type,target_id,reason,created_at)
                        VALUES(?,?,?,?,?)""", (uid, kind, target, reason, now))
    require(saved.rowcount, "已经举报过此内容", 409)
    return {"id": saved.lastrowid}


def remove_content(db, kind, target, owner=None):
    if kind == "post":
        row = one(db, "SELECT user_id FROM posts WHERE id=? AND deleted=0", (target,))
    else:
        row = one(db, "SELECT user_id,post_id FROM comments WHERE id=? AND deleted=0", (target,))
    require(row, "内容不存在", 404)
    require(owner is None or owner == row["user_id"], "只能删除自己的内容", 403)
    if kind == "post":
        db.execute("UPDATE posts SET deleted=1,pinned=0,cover_ext='',cover_ver=0 WHERE id=?", (target,))
        db.deleted_post = target
        db.execute("""UPDATE reports SET status='done' WHERE status='pending' AND target_type='comment'
                   AND target_id IN (SELECT id FROM comments WHERE post_id=?)""", (target,))
    else:
        db.execute("UPDATE comments SET deleted=1 WHERE id=?", (target,))
        db.execute("UPDATE posts SET comment_count=comment_count-1 WHERE id=?", (row["post_id"],))
    db.execute("UPDATE reports SET status='done' WHERE status='pending' AND target_type=? AND target_id=?",
               (kind, target))


def recommenders(db, start, end, limit):
    # Count votes active just before the exclusive period boundary. A vote added
    # or withdrawn after midnight must not change a not-yet-settled leaderboard.
    return db.execute("""WITH scores AS (
          SELECT p.id,p.user_id,p.song_title,p.artist,p.platform,p.cover_ext,p.cover_ver,
                 count(l.id) AS votes
          FROM posts p JOIN users u ON p.user_id=u.id JOIN likes l ON l.post_id=p.id
          WHERE p.post_type='song' AND p.created_at>=? AND p.created_at<? AND p.hidden=0 AND p.deleted=0 AND u.banned=0
          AND l.created_at<? AND (l.removed_at IS NULL OR l.removed_at>=?)
          GROUP BY p.id),
        ranked AS (
          SELECT *,sum(votes) OVER(PARTITION BY user_id) AS score,
          row_number() OVER(PARTITION BY user_id ORDER BY votes DESC,id) AS rn FROM scores)
        SELECT r.*,a.* FROM ranked r JOIN authors a ON a.author_id=r.user_id WHERE rn=1
        ORDER BY score DESC,votes DESC,r.id LIMIT ?""", (start, end, end, end, limit)).fetchall()


def settle(db, now, periods=("month", "week")):
    # Caller holds BEGIN IMMEDIATE. Award both periods before choosing what to wear.
    best = {}
    count = 0
    for period in periods:
        start, end = period_bounds(period, now, True)
        if one(db, "SELECT 1 FROM leaderboard_awards WHERE period=? AND start_at=?", (period, start)):
            continue
        for rank, row in enumerate(recommenders(db, start, end, 3), 1):
            code = period + ("1" if rank == 1 else "2")
            tid = one(db, "SELECT id FROM titles WHERE code=?", (code,))[0]
            uid = row["user_id"]
            db.execute("""INSERT INTO leaderboard_awards(period,start_at,end_at,rank,user_id,title_id,
                          post_id,like_count,awarded_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                       (period, start, end, rank, uid, tid, row["id"], row["score"], now))
            grant(db, uid, tid, now, False)
            priority = {"month1": 4, "week1": 3, "month2": 2, "week2": 1}[code]
            best[uid] = max(best.get(uid, (0, 0)), (priority, tid))
            count += 1
    for uid, (_, tid) in best.items():
        db.execute("UPDATE users SET current_title=? WHERE id=? AND current_title IS NULL", (tid, uid))
    return count


def build_playlist(period, start, end, posts):
    seen, tracks = set(), []
    for row in posts:
        key = row["song_key"] or row["id"]
        if key in seen:
            continue
        seen.add(key)
        tracks.append(dict(
            rank=len(tracks) + 1, post_id=row["id"], song_title=row["song_title"],
            artist=row["artist"], album=row["album"], platform=row["platform"], cover_url=cover_url(row),
            audio_url=f"{PREFIX}/posts/{row['id']}?audio=1", like_count=row["like_count"],
            author_name=row["display_name"],
        ))
        if len(tracks) == 20:
            break
    label = "本周" if period == "week" else "本月"
    first, last = datetime.fromtimestamp(start, CST), datetime.fromtimestamp(end - 1, CST)
    return dict(id=f"{period}-{start}", period=period, title=f"{label}热榜歌单 · {first:%m/%d} - {last:%m/%d}",
                start_at=start, end_at=end, track_count=len(tracks), total_likes=sum(t["like_count"] for t in tracks),
                covers=[t["cover_url"] for t in tracks if t["cover_url"]][:4], tracks=tracks)


def export_playlist(playlist, fmt):
    m3u = fmt == "m3u"
    lines = ["#EXTM3U"] if m3u else []
    for track in playlist["tracks"]:
        # Keep user-supplied newlines out of M3U directives and URLs.
        label = " ".join(f"{track['song_title']} - {track['artist']}".split())
        if m3u:
            lines.extend((f"#EXTINF:-1,{label}", track["audio_url"]))
        else:
            lines.append(label)
    mime = "audio/x-mpegurl" if m3u else "text/plain"
    return "".join(line + "\n" for line in lines).encode("utf-8"), mime + "; charset=utf-8"


def leaderboard(db, period, now, token):
    viewer = require_user(db, token, now)["id"] if token else 0
    start, end = period_bounds(period, now)
    prev, _ = period_bounds(period, now, True)
    posts = db.execute("""SELECT p.*,EXISTS(SELECT 1 FROM likes WHERE post_id=p.id AND user_id=?
                    AND removed_at IS NULL) AS liked FROM post_cards p JOIN users u ON u.id=p.author_id
                    WHERE p.post_type='song' AND u.banned=0 AND p.created_at>=? AND p.created_at<?
                    ORDER BY p.like_count DESC,p.id LIMIT 20""", (viewer, start, end)).fetchall()
    top = [dict(rank=i, author=author(r), like_count=r["score"],
                best_post=dict(id=r["id"], song_title=r["song_title"], artist=r["artist"],
                               platform=r["platform"], cover_url=cover_url(r), like_count=r["votes"]))
           for i, r in enumerate(recommenders(db, start, end, 10), 1)]
    winners = db.execute("""SELECT w.rank,w.like_count,w.post_id,a.*,t.id AS tid,t.name,t.icon,t.style
        FROM leaderboard_awards w JOIN authors a ON a.author_id=w.user_id JOIN titles t ON w.title_id=t.id
        WHERE w.period=? AND w.start_at=? ORDER BY w.rank""", (period, prev))
    last = [dict(rank=r["rank"], author=author(r), like_count=r["like_count"], post_id=r["post_id"],
                 title=dict(id=r["tid"], name=r["name"], icon=r["icon"], style=r["style"])) for r in winners]
    return dict(period=period, start_at=start, end_at=end, top_posts=[card(r) for r in posts],
                top_recommenders=top, last_winners=last, playlist=build_playlist(period, start, end, posts))


def audit(db, now, ip, action, detail):
    db.execute("INSERT INTO audit_log(created_at,ip,action,detail) VALUES(?,?,?,?)",
               (now, ip, action, json.dumps(detail, ensure_ascii=False)))


def admin_action(db, data, ip, now, avatars):
    action = field(data, "action", 1, 40)
    detail = {}
    if action in ("set_admin", "ban", "mute", "grant_title", "revoke_title", "reset_avatar"):
        uid = number(data.get("user_id"))
        require(one(db, "SELECT id FROM users WHERE id=?", (uid,)), "用户不存在", 404)
        detail["user_id"] = uid
        if action == "reset_avatar":
            set_avatar(db, avatars, uid, now)
        elif action in ("set_admin", "ban"):
            enabled = data.get("enabled")
            require(type(enabled) is bool)
            detail["enabled"] = enabled
            if action == "ban":
                db.execute("UPDATE users SET banned=? WHERE id=?", (enabled, uid))
                if enabled:
                    db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
            else:
                db.execute("UPDATE users SET is_admin=? WHERE id=?", (enabled, uid))
        elif action == "mute":
            hours = number(data.get("hours"), 0, 168)
            require(hours in (0, 1, 24, 168))
            detail["hours"] = hours
            db.execute("UPDATE users SET muted_until=? WHERE id=?", (now + 3600 * hours if hours else 0, uid))
        else:
            tid = number(data.get("title_id"))
            require(one(db, "SELECT id FROM titles WHERE id=?", (tid,)), "未找到头衔", 404)
            detail["title_id"] = tid
            if action == "grant_title":
                equip = data.get("equip", True)
                require(type(equip) is bool)
                grant(db, uid, tid, now, equip)
                detail["equip"] = equip
            else:
                require(db.execute("DELETE FROM user_titles WHERE user_id=? AND title_id=?", (uid, tid)).rowcount,
                        "用户尚未获得该头衔")
                db.execute("UPDATE users SET current_title=NULL WHERE id=? AND current_title=?", (uid, tid))
    elif action in ("create_title", "edit_title"):
        name = field(data, "name", 1, 32)
        icon = field(data, "icon", 0, 12, "✦")
        style = field(data, "style", 1, 16)
        description = field(data, "description", 0, 180)
        require(style in STYLES, "请选择预设头衔样式")
        try:
            if action == "create_title":
                tid = db.execute("INSERT INTO titles(name,icon,style,description) VALUES(?,?,?,?)",
                                 (name, icon, style, description)).lastrowid
            else:
                tid = number(data.get("title_id"))
                require(db.execute("UPDATE titles SET name=?,icon=?,style=?,description=? WHERE id=?",
                                   (name, icon, style, description, tid)).rowcount, "未找到头衔", 404)
        except sqlite3.IntegrityError:
            raise Problem("已有同名头衔", 409) from None
        detail = dict(title_id=tid, name=name, icon=icon, style=style, description=description)
    elif action in ("pin", "hide"):
        pid = number(data.get("post_id"))
        enabled = data.get("enabled")
        require(type(enabled) is bool)
        if action == "pin":
            saved = db.execute("UPDATE posts SET pinned=? WHERE id=? AND deleted=0", (enabled, pid))
        else:
            saved = db.execute("UPDATE posts SET hidden=? WHERE id=? AND deleted=0", (enabled, pid))
        require(saved.rowcount, "帖子不存在", 404)
        detail = dict(post_id=pid, enabled=enabled)
    elif action in ("delete_post", "delete_comment"):
        kind = "post" if action == "delete_post" else "comment"
        target = number(data.get(kind + "_id"))
        remove_content(db, kind, target)
        detail = {"id": target}
    elif action == "resolve_report":
        rid = number(data.get("report_id"))
        resolution = data.get("resolution")
        require(resolution in ("done", "dismissed", "delete"))
        row = one(db, "SELECT * FROM reports WHERE id=? AND status='pending'", (rid,))
        require(row, "举报不存在或已处理", 409)
        if resolution == "delete":
            remove_content(db, row["target_type"], row["target_id"])
        db.execute("UPDATE reports SET status=? WHERE id=?", ("done" if resolution == "delete" else resolution, rid))
        detail = dict(report_id=rid, resolution=resolution, target_type=row["target_type"], target_id=row["target_id"])
    elif action == "set_words":
        entries = data.get("words")
        require(isinstance(entries, list) and len(entries) <= 500, "最多设置 500 个词组")
        entries = list(dict.fromkeys(field({"word": w}, "word", 1, 48) for w in entries))
        require(all(compact(w) for w in entries), "词组应包含文字或数字")
        previous = words(db)
        db.execute("UPDATE settings SET value=? WHERE key=?", (json.dumps(entries, ensure_ascii=False), "blocked_words"))
        detail = dict(added=sorted(set(entries)-set(previous)), removed=sorted(set(previous)-set(entries)))
    elif action == "settle":
        period = data.get("period", "both")
        require(period in ("week", "month", "both"))
        count = settle(db, now, ("month", "week") if period == "both" else (period,))
        detail = dict(period=period, awarded=count)
    else:
        raise Problem("未知管理操作")
    audit(db, now, ip, action, detail)
    return detail


def admin_data(db, q):
    section = q.get("section", "users")
    page, limit, offset = pagination(q)
    args = (limit + 1, offset)
    stats = one(db, """SELECT (SELECT count(*) FROM users) AS users,
          (SELECT count(*) FROM posts WHERE deleted=0) AS posts,
          (SELECT count(*) FROM comments c JOIN posts p ON p.id=c.post_id WHERE c.deleted=0 AND p.deleted=0) AS comments,
          (SELECT count(*) FROM reports WHERE status='pending') AS reports,
          (SELECT count(*) FROM (SELECT period,start_at FROM leaderboard_awards GROUP BY period,start_at)) AS boards""")
    if section == "users":
        search = field(q, "q", 0, 60)
        rows = db.execute("""SELECT u.id,u.username,u.display_name,u.is_admin,u.banned,u.muted_until,u.created_at,
            u.avatar_ext,u.avatar_ver,t.name,t.icon,t.style FROM users u LEFT JOIN titles t ON u.current_title=t.id
            WHERE instr(u.username_norm,?) OR instr(u.display_name,?) OR CAST(u.id AS TEXT)=?
            ORDER BY u.id DESC LIMIT ? OFFSET ?""", (search.casefold(), search, search, *args))
    elif section == "titles":
        rows = db.execute("SELECT * FROM titles ORDER BY id DESC LIMIT ? OFFSET ?", args)
    elif section == "posts":
        rows = db.execute("""SELECT p.id,p.post_type,u.username,p.song_title,p.artist,p.comment,p.tags,p.lyric_quote,p.cover_ext,p.cover_ver,
                       p.album,p.hidden,p.pinned,p.like_count,p.created_at FROM posts p JOIN users u ON p.user_id=u.id
                       WHERE p.deleted=0 ORDER BY p.id DESC LIMIT ? OFFSET ?""", args)
    elif section == "comments":
        rows = db.execute("""SELECT c.id,c.content,c.created_at,c.post_id,u.username FROM comments c
                  JOIN users u ON u.id=c.user_id JOIN posts p ON c.post_id=p.id
                  WHERE c.deleted=0 AND p.deleted=0 ORDER BY c.id DESC LIMIT ? OFFSET ?""", args)
    elif section == "reports":
        rows = db.execute("""SELECT r.*,u.username,p.song_title,p.comment,p.lyric_quote,c.content
                  FROM reports r JOIN users u ON r.user_id=u.id
                  LEFT JOIN posts p ON r.target_type='post' AND p.id=r.target_id
                  LEFT JOIN comments c ON r.target_type='comment' AND c.id=r.target_id
                  ORDER BY (r.status='pending') DESC,r.id DESC LIMIT ? OFFSET ?""", args)
    elif section == "boards":
        rows = db.execute("""SELECT w.*,u.username,t.name,t.icon,t.style FROM leaderboard_awards w
                         JOIN users u ON u.id=w.user_id JOIN titles t ON t.id=w.title_id
                         ORDER BY w.end_at DESC,w.period,w.rank LIMIT ? OFFSET ?""", args)
    elif section == "audit":
        rows = db.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ? OFFSET ?", args)
    elif section == "words":
        return dict(stats=dict(stats), words=words(db), items=[], has_more=False)
    else:
        raise Problem("未知管理栏目")
    items = [dict(row) for row in rows]
    if section == "users":
        for item in items:
            item["avatar_url"] = avatar_url(item, item["id"])
            del item["avatar_ext"], item["avatar_ver"]
    elif section == "posts":
        for item in items:
            item["cover_url"] = cover_url(item)
            del item["cover_ext"], item["cover_ver"]
    return dict(stats=dict(stats), items=items[:limit], has_more=len(items) > limit, page=page)


def render_admin_login():
    nonce = secrets.token_urlsafe(24)
    return ADMIN_LOGIN_HTML.replace("__NONCE__", html.escape(nonce)), nonce


ADMIN_LOGIN_HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>巴士提词器 · 社区管理登录</title>
<style nonce="__NONCE__">
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:20px;
color:#fff1f4;background:radial-gradient(ellipse at 18% 10%,#48263e,transparent 58%),#110f19;
font:15px/1.65 system-ui,sans-serif;color-scheme:dark}
main{width:min(100%,410px);background:linear-gradient(145deg,#332335,#1b1929);
border:1px solid #f4bce02e;border-radius:24px;padding:30px;box-shadow:0 20px 70px #0005}
small{color:#f4b1c3;letter-spacing:.12em}h1{margin:6px 0 22px;font-size:24px}
form{display:grid;gap:12px}input,button{font:inherit;border-radius:12px;padding:12px 15px;width:100%}
input{background:#15111d;border:1px solid #775568}input:focus{outline:2px solid #ffc1d5}
button{color:#291324;background:linear-gradient(115deg,#ffc4ba,#e0a8fc);border:0;font-weight:700;cursor:pointer}
button:disabled{opacity:.6}p{color:#cbbcd5;font-size:13px;margin:0}#status{color:#ffafba}
</style></head><body><main><small>✦　巴士提词器</small><h1>社区管理登录</h1>
<form method="post"><label for="secret">管理口令</label>
<input type="password" id="secret" required maxlength="128" autocomplete="current-password">
<button type="submit">进入后台</button><p>登录后，本浏览器可在 30 天内直接访问收藏的管理页。共用设备上请使用「退出管理」。</p>
<p role="alert" id="status"></p></form></main>
<script nonce="__NONCE__">
'use strict';
const form=document.querySelector('form'),button=form.querySelector('button');
const input=document.getElementById('secret'),statusText=document.getElementById('status');
form.onsubmit=async event=>{
 event.preventDefault();
 if(button.disabled)return;
 button.disabled=true;statusText.textContent='';
 try{
  const response=await fetch(location.pathname+'/login',{method:'POST',credentials:'same-origin',
   headers:{'Content-Type':'application/json'},redirect:'error',cache:'no-store',
   body:JSON.stringify({token:input.value.trim()})});
  const result=await response.json();
  if(!response.ok||!result.ok)throw Error(result.error||'登录未成功，请重试。');
  input.value='';location.replace(location.pathname);
 }catch(e){statusText.textContent=e.message;input.select();button.disabled=false}
};
</script></body></html>"""


def render_admin():
    nonce = secrets.token_urlsafe(24)
    labels = ("幻彩流光", "星穹曜金", "绯红炽焰", "紫渊星纹", "极光青翠", "暗夜玫瑰", "周榜金冠")
    samples = "".join(
        f'<button type="button" class="badge {html.escape(style)}" data-style="{html.escape(style)}">'
        f'{html.escape(label)}</button>' for style, label in zip(STYLES, labels))
    return ADMIN_HTML.replace("__NONCE__", html.escape(nonce)).replace("__STYLES__", samples), nonce


ADMIN_HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>巴士提词器 · 社区管理</title>
<style nonce="__NONCE__">
.avatar{width:42px;height:42px;object-fit:cover;border:2px solid #efadc7;border-radius:50%}
.cover{width:56px;height:56px;object-fit:cover;border:1px solid #efadc766;border-radius:12px}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 8% 0,#49263888,transparent 45%),
radial-gradient(ellipse at right top,#34305b77,transparent 42%),#100e16;color:#f6edf2;
font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif;min-height:100vh;color-scheme:dark}
main{max-width:1160px;margin:auto;padding:36px 22px}h1,h2,p{margin:0}h1{font-size:clamp(22px,3vw,32px)}
small,.muted{color:#bfb3ca}small{letter-spacing:.07em}h2{font-size:17px;color:#ffe2ea}
header,.row,nav,.tools{display:flex;flex-wrap:wrap;align-items:center;gap:10px}header{justify-content:space-between}
button,input,textarea{font:inherit;border:1px solid #fff2;background:#24202f;color:inherit;border-radius:11px;padding:8px 14px}
button{cursor:pointer}button:hover{border-color:#f3abc2;background-color:#412b40}button:disabled{opacity:.45;cursor:default}
input,textarea{min-width:0;max-width:100%;background:#110f1a}textarea{width:100%;resize:vertical}
:focus-visible{outline:2px solid #ffb6ca;outline-offset:3px}.danger{color:#ffa1ad}.primary,nav [aria-current=true]{
color:#291423;background:linear-gradient(110deg,#f9c9cb,#db98b9);font-weight:700}
#stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:12px;margin:26px 0}
article,.tile,.panel{border:1px solid #ffe6fa1c;background:linear-gradient(125deg,#262130ed,#1b1825f5);
box-shadow:inset 0 1px #ffffff09,0 9px 24px #0001;border-radius:18px;padding:19px;overflow-wrap:anywhere}
.tile b{display:block;font-size:28px;color:#ffc4d3;font-variant-numeric:tabular-nums}
nav{padding-bottom:18px;border-bottom:1px solid #fff2}nav button{background:transparent}
#list,.panel{display:grid;gap:12px;margin:16px 0}article{display:grid;gap:9px}article p{white-space:pre-wrap}
.tools button{font-size:13px;padding:6px 11px}.tools{gap:7px}#search{margin-top:16px}
#toast{position:fixed;z-index:5;bottom:18px;left:50%;transform:translateX(-50%);max-width:92vw;
background:#42293e;color:white;box-shadow:0 10px 42px #0008;border-radius:14px;padding:12px 20px}
#toast:empty,[hidden]{display:none!important}#pager{justify-content:center;margin-top:20px}
#forge .layout{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:18px}
#preview{background:radial-gradient(ellipse,#48244980,transparent 66%),radial-gradient(#eedaff24 1px,transparent 1px) 0 0/22px 22px,#110e1d;
border:1px solid #fff1;border-radius:16px;display:grid;place-content:center;justify-items:center;padding:24px;gap:13px;min-height:180px;text-align:center}
#preview .badge{font-size:clamp(16px,2vw,22px);padding:10px 20px}
#forge input[name=name]{flex:1}#forge input[name=icon]{width:90px}#edit{display:grid;gap:12px}
.badge{position:relative;isolation:isolate;display:inline-block;padding:5px 13px;font-weight:700;font-size:14px;border-radius:99px;
border:1px solid currentColor;overflow:hidden;max-width:100%;vertical-align:middle;overflow-wrap:anywhere;letter-spacing:.04em}
.badge[aria-pressed=true]{outline:2px solid #ffe9f5;outline-offset:3px}
.prism{background:linear-gradient(110deg,#ffc9eb,#9cfdff,#e1bfff,#ffe3a1,#ffc9eb);background-size:300% 100%;
color:#271937;box-shadow:0 0 20px #edaaff45;animation:prism 5s linear infinite alternate}
@keyframes prism{to{background-position:100% 50%}}
.mythic{color:#ffdf89;background:radial-gradient(#f7e7a566 .8px,transparent 1px) 0 0/10px 10px,linear-gradient(120deg,#4c2b12,#221836);text-shadow:0 0 10px #ffbb53}
.gold{color:#ffe3a1;background:linear-gradient(105deg,#654020,#312219)}.crimson{color:#ffd2c7;background:linear-gradient(115deg,#621d35,#ba3929,#641433);box-shadow:0 0 13px #ff482530}
.violet{color:#e5cdff;background:radial-gradient(#fff6 .7px,transparent 1px) 0 0/9px 9px,#402568}
.mint{color:#aeffdf;background:linear-gradient(135deg,#143f40,#205d4a,#17364a)}
.rose{color:#ffccd7;background:linear-gradient(135deg,#662540,#382236)}
.badge:after{content:"";position:absolute;inset:0;pointer-events:none;
background:linear-gradient(112deg,transparent 30%,#fff4,transparent 64%);transform:translateX(-110%);animation:sweep 6s infinite}
@keyframes sweep{30%,100%{transform:translateX(110%)}}
@media(prefers-reduced-motion:reduce){.badge,.badge:after{animation:none}}
@media(max-width:700px){main{padding:20px 12px}#forge .layout{grid-template-columns:1fr}nav{gap:6px}nav button{padding:7px 9px}.tile{padding:12px}}
</style></head><body>
<main><header><div><small>✦　LIMBUSLYRIC　/　社区管理</small><h1>巴士提词器 · 荐曲社区</h1></div>
<div class="tools"><button id="refresh">刷新数据</button><button id="logout">退出管理</button></div></header>
<div id="stats"></div><nav id="nav" aria-label="管理栏目"></nav>
<form id="search" class="row"><input id="query" maxlength="60" placeholder="账号、昵称或用户编号"><button>搜索用户</button></form>
<section class="panel" id="forge" hidden><h2>✨ 酷炫头衔工坊</h2>
<div class="layout"><div id="preview"><small>佩戴效果</small><div id="sample"></div><p id="description"></p></div>
<form id="edit"><div class="row"><input name="icon" aria-label="图标" maxlength="12" value="✦">
<input name="name" placeholder="头衔名称" maxlength="32" required></div>
<div class="row" id="palette">__STYLES__</div>
<textarea name="description" placeholder="描述与获取条件" rows="2" maxlength="180"></textarea>
<div class="row"><button class="primary" id="save">创建头衔</button><button type="button" id="reset">新建</button></div></form></div>
<div class="row"><label>目标用户编号　<input id="recipient" type="number" min="1" placeholder="可在用户页选取"></label>
<span class="muted" id="recipientName"></span></div><p class="muted">选择下方头衔即可授予或收回。编辑头衔会同步更新所有佩戴者的展示。</p>
</section>
<section class="panel" id="words" hidden><h2>违禁词库</h2><p class="muted">每行一个词组。添加或删除后保存，即时生效。</p>
<textarea id="terms" rows="12" aria-label="违禁词列表"></textarea><div><button class="primary" id="saveWords">保存词库</button></div></section>
<section class="panel" id="boards" hidden><h2>榜单结算 · 北京时间</h2><p>结算上一自然周和上一自然月。已发放的奖励不会重复发放。</p>
<div><button id="settle" class="primary">结算上期周榜与月榜</button></div></section>
<div id="list"></div><div class="row" id="pager"><button id="prev">上一页</button><span id="page"></span><button id="next">下一页</button></div>
<div role="status" id="toast"></div></main>
<script nonce="__NONCE__">
'use strict';
const $=id=>document.getElementById(id);
const token=new URL(location.href).searchParams.get('token');
history.replaceState(null,'',location.pathname);
const sections={users:'用户管理',titles:'✨ 头衔工坊',posts:'帖子',comments:'评论',reports:'举报队列',words:'违禁词库',boards:'榜单与奖励',audit:'操作审计'};
const labels={users:'注册用户',posts:'荐曲帖子',comments:'评论',reports:'待处理举报',boards:'已结算榜单'};
let section='users',page=1,serial=0,busy=false,timer,editing=null,style='prism';
function node(tag,text,cls=''){
 const n=document.createElement(tag);n.className=cls;n.textContent=text;return n;
}
function button(text,fn,cls=''){
 const b=node('button',text,cls);b.type='button';b.onclick=fn;return b;
}
function toast(text){
 $('toast').textContent=text;clearTimeout(timer);timer=setTimeout(()=>$('toast').textContent='',3800);
}
function adminHeaders(){return token?{'X-Admin-Token':token}:{}}
async function api(path,data){
 const res=await fetch(location.pathname+path,{method:data?'POST':'GET',cache:'no-store',redirect:'error',credentials:'same-origin',
 headers:{...adminHeaders(),'Content-Type':'application/json'},body:data?JSON.stringify(data):undefined});
 const result=await res.json();
 if(!result.ok)throw Error(result.error);return result;
}
async function act(action,args={},warning=''){
 if(busy||(warning&&!confirm(warning)))return;
 busy=true;
 try{
  const result=await api('/action',{action,...args});
  if(action==='edit_title'||action==='create_title')resetForm();
  toast(action==='settle'?'本次发放 '+result.awarded+' 份奖励':'操作已保存');
  await load();
 }catch(e){toast(e.message)}finally{busy=false}
}
const palette=Array.from($('palette').children);
function badge(t){
 const cls=palette.some(b=>b.dataset.style===t.style)?t.style:'rose';
 return node('span',((t.icon||'')+' '+t.name).trim(),'badge '+cls);
}
function preview(){
 const v=Object.fromEntries(new FormData($('edit')));
 $('sample').replaceChildren(badge({...v,name:v.name||'星穹缔造者 · 站长',style}));
 $('description').textContent=v.description||'选择样式，实时预览效果';
 for(const b of palette)b.setAttribute('aria-pressed',String(style===b.dataset.style));
}
function resetForm(t){
 editing=t?.id||null;style=t?.style||'prism';
 for(const key of ['name','description','icon'])$('edit').elements.namedItem(key).value=t?.[key]??(key==='icon'?'✦':'');
 $('save').textContent=t?'保存修改':'创建头衔';preview();
}
for(const b of palette)b.onclick=()=>{style=b.dataset.style;preview()};
$('edit').oninput=preview;$('reset').onclick=()=>resetForm();
$('edit').onsubmit=e=>{
 e.preventDefault();
 act(editing?'edit_title':'create_title',{...Object.fromEntries(new FormData(e.currentTarget)),style,title_id:editing});
};
$('recipient').oninput=()=>$('recipientName').textContent='';
function assign(t,revoke){
 const id=Number($('recipient').value);
 if(!Number.isSafeInteger(id)||id<1)return toast('请先填写目标用户编号');
 act(revoke?'revoke_title':'grant_title',{user_id:id,title_id:t.id,equip:true},revoke?'确定收回用户 #'+id+' 的「'+t.name+'」？':'');
}
function date(ts){return new Date(ts*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})}
async function hiddenCover(pic,id){
 try{
  const res=await fetch(location.pathname+'/cover/'+id,{headers:adminHeaders(),credentials:'same-origin',cache:'no-store',redirect:'error'});
  if(!res.ok)throw Error();
  const blob=await res.blob();
  if(!pic.isConnected)return;
  const url=URL.createObjectURL(blob);
  pic.onload=pic.onerror=()=>URL.revokeObjectURL(url);
  pic.src=url;
 }catch{pic.remove()}
}
function show(r){
 const card=node('article',''),head=node('div','','row'),tools=node('div','','tools');
 card.append(head);
 const title=t=>head.append(node('h2',t)),para=t=>card.append(node('p',t)),info=t=>card.append(node('div',t,'muted'));
 const add=(text,fn,danger)=>tools.append(button(text,fn,danger?'danger':''));
 if(section==='users'){
  if(r.avatar_url){
   const pic=node('img','','avatar');pic.alt='头像';pic.loading='lazy';pic.src=r.avatar_url;head.append(pic);
   add('重置头像',()=>act('reset_avatar',{user_id:r.id},'确认重置 @'+r.username+' 的头像？'),true);
  }
  title('#'+r.id+'  '+r.display_name+'  @'+r.username);
  if(r.name)head.append(badge(r));
  info([date(r.created_at),r.is_admin?'管理员':'成员',r.banned?'已封禁':'',r.muted_until>Date.now()/1000?'禁言至 '+date(r.muted_until):''].filter(Boolean).join(' · '));
  add('授予头衔',()=>{$('recipient').value=r.id;$('recipientName').textContent='@'+r.username;go('titles')});
  add(r.is_admin?'取消管理员':'设为管理员',()=>act('set_admin',{user_id:r.id,enabled:!r.is_admin},'确认修改 @'+r.username+' 的权限？'));
  for(const [hours,label] of [[1,'禁言 1h'],[24,'禁言 24h'],[168,'禁言 7 天'],[0,'解除禁言']])add(label,()=>act('mute',{user_id:r.id,hours}));
  add(r.banned?'解封':'封禁',()=>act('ban',{user_id:r.id,enabled:!r.banned},'确认修改 @'+r.username+' 的封禁状态？'),true);
 }else if(section==='titles'){
  head.append(badge(r));info('#'+r.id+' · '+r.description);
  add('编辑',()=>{resetForm(r);$('forge').scrollIntoView()});
  add('授予并佩戴',()=>assign(r,false));add('收回',()=>assign(r,true),true);
 }else if(section==='posts'){
  const discussion=r.post_type==='discussion';
  head.append(node('span',discussion?'[帖子]':'[推歌]',discussion?'badge violet':'badge mint'));
  if(r.cover_url){
   const pic=node('img','','cover');pic.alt=discussion?'帖子配图':'歌曲封面';head.append(pic);
   if(r.hidden)hiddenCover(pic,r.id);
   else{pic.loading='lazy';pic.src=r.cover_url}
  }
  title('#'+r.id+'  '+r.song_title+(r.artist?' / '+r.artist:''));
  info(['@'+r.username,date(r.created_at),r.like_count+' 赞',r.album].filter(Boolean).join(' · '));
  para([r.lyric_quote,r.comment,JSON.parse(r.tags).join(' · ')].filter(Boolean).join('\n'));
  add(r.pinned?'取消置顶':'置顶',()=>act('pin',{post_id:r.id,enabled:!r.pinned}));
  add(r.hidden?'恢复':'隐藏',()=>act('hide',{post_id:r.id,enabled:!r.hidden}));
  add('删除',()=>act('delete_post',{post_id:r.id},'确认删除此帖？'),true);
 }else if(section==='comments'){
  title('评论 #'+r.id+' · 帖子 #'+r.post_id);info('@'+r.username+' · '+date(r.created_at));para(r.content);
  add('删除',()=>act('delete_comment',{comment_id:r.id},'确认删除评论？'),true);
 }else if(section==='reports'){
  title('举报 #'+r.id+' · '+(r.target_type==='post'?'帖子':'评论')+' #'+r.target_id);
  info('@'+r.username+' · '+date(r.created_at)+' · '+({pending:'待处理',done:'已处理',dismissed:'已驳回'})[r.status]);
  para('举报理由　'+r.reason);para([r.song_title,r.lyric_quote,r.comment,r.content].filter(Boolean).join('\n'));
  if(r.status==='pending')for(const [resolution,label] of [['done','标记已处理'],['dismissed','驳回'],['delete','删除被举报内容']])
    add(label,()=>act('resolve_report',{report_id:r.id,resolution},resolution==='delete'?'确认删除被举报内容？':''),resolution==='delete');
 }else if(section==='boards'){
  title((r.period==='week'?'周榜':'月榜')+' 第 '+r.rank+' 名　@'+r.username);head.append(badge(r));
  info(date(r.start_at)+' 起 · '+r.like_count+' 赞');
 }else{
  title('#'+r.id+'　'+r.action);info(date(r.created_at)+' · '+r.ip);para(r.detail);
 }
 if(tools.childNodes.length)card.append(tools);return card;
}
async function load(){
 const id=++serial;
 try{
  const data=await api('/data?'+new URLSearchParams({section,page,q:$('query').value.trim()}));
  if(id!==serial)return;
  $('stats').replaceChildren(...Object.entries(labels).map(([key,label])=>{
    const tile=node('div','','tile');tile.append(node('small',label),node('b',data.stats[key]));return tile;
  }));
  if(data.words)$('terms').value=data.words.join('\n');
  $('list').replaceChildren(...data.items.map(show));
  if(section!=='words'&&!data.items.length)$('list').append(node('p','暂无记录','muted'));
  $('page').textContent='第 '+page+' 页';$('prev').disabled=page===1;$('next').disabled=!data.has_more;
  $('pager').hidden=page===1&&!data.has_more;
 }catch(e){toast(e.message)}
}
function go(key){
 section=key;page=1;$('list').replaceChildren();$('pager').hidden=true;
 for(const [el,tab] of Object.entries({search:'users',forge:'titles',words:'words',boards:'boards'}))$(el).hidden=tab!==key;
 for(const b of $('nav').children)b.setAttribute('aria-current',String(b.dataset.key===key));
 load();
}
for(const [key,label] of Object.entries(sections)){
 const b=button(label,()=>go(key));b.dataset.key=key;$('nav').append(b);
}
$('search').onsubmit=e=>{e.preventDefault();page=1;load()};
$('refresh').onclick=load;$('prev').onclick=()=>{page--;load()};$('next').onclick=()=>{page++;load()};
$('saveWords').onclick=()=>act('set_words',{words:$('terms').value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)},'保存并立即应用新词库？');
$('settle').onclick=()=>act('settle',{period:'both'});
$('logout').onclick=async()=>{
 if(busy)return;
 busy=true;
 try{await api('/logout',{});location.replace(location.pathname)}
 catch(e){toast(e.message);busy=false}
};
preview();go('users');
</script></body></html>"""


def client_ip(handler):
    peer = ipaddress.ip_address(handler.client_address[0])
    if peer.is_loopback:
        try:
            peer = ipaddress.ip_address(handler.headers.get("X-Real-IP", "").strip())
        except ValueError:
            pass
    return str(getattr(peer, "ipv4_mapped", None) or peer)


class Handler(BaseHTTPRequestHandler):
    server_version = "LimbusCommunity"
    sys_version = ""

    def log_message(self, *args):
        # BaseHTTPRequestHandler logs the complete request target (including admin query tokens).
        pass

    def end_headers(self):
        if getattr(self, "admin_cookie_header", None):
            self.send_header("Set-Cookie", self.admin_cookie_header)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        age = getattr(self, "cache_age", 0)
        self.send_header("Cache-Control", f"public, max-age={age}" if age else "no-store")
        self.send_header("X-Frame-Options", "DENY")
        super().end_headers()

    def send_body(self, status, payload, nonce=None):
        binary = isinstance(payload, bytes)
        self.cache_age = 0
        if binary:
            route = urlsplit(self.path).path
            if route.startswith(PREFIX + "/cover/"):
                self.cache_age = 600
            elif route.startswith(PREFIX + "/avatar/"):
                self.cache_age = 300
            body, mime = payload, nonce
        elif nonce:
            body = payload.encode("utf-8")
            mime = "text/html; charset=utf-8"
        else:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            mime = "application/json; charset=utf-8"
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        if binary:
            self.send_header("Content-Security-Policy", "default-src 'none'")
        elif nonce:
            self.send_header("Content-Security-Policy",
                             f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                             "connect-src 'self'; img-src 'self' blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def send_audio(self, audio):
        with audio.open() as (stream, size):
            ranges = self.headers.get_all("Range", [])
            start, end = 0, size - 1
            self.cache_age = 0
            if ranges:
                interval = audio_range(ranges[0], size) if len(ranges) == 1 else None
                if interval is None:
                    self.send_response(416)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                start, end = interval
            stream.seek(start)
            remaining = end - start + 1
            self.cache_age = 1800
            self.send_response(206 if ranges else 200)
            self.send_header("Content-Type", audio.mime)
            self.send_header("Content-Length", str(remaining))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("X-Audio-Source", audio.source)
            if ranges:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            # Once headers have gone out, never append a JSON error to a partial stream.
            try:
                while remaining:
                    chunk = stream.read(min(65536, remaining))
                    if not chunk:
                        self.close_connection = True
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except OSError:
                self.close_connection = True

    def body(self, path):
        lengths = self.headers.get_all("Content-Length", [])
        require(not self.headers.get_all("Transfer-Encoding") and len(lengths) <= 1, "无效的请求长度")
        raw = lengths[0] if lengths else "0"
        require(re.fullmatch(r"[0-9]{1,12}", raw), "无效的请求长度")
        size = int(raw)
        limit = MAX_BODY
        if self.command == "POST":
            limit = {"/me/avatar": MAX_AVATAR_BODY, "/posts": MAX_POST_BODY}.get(path, MAX_BODY)
        require(size <= limit, f"请求体不能超过 {limit // 1024} KB", 413)
        if not size:
            return {}
        require(self.command == "POST" and self.headers.get_content_type() == "application/json",
                "请提交 JSON 数据", 415)
        payload = self.rfile.read(size)
        require(len(payload) == size, "请求体不完整")
        data = json.loads(payload.decode("utf-8"))
        require(isinstance(data, dict), "请提交 JSON 对象")
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return data

    def valid_admin_cookie(self):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except CookieError:
            return False
        found = cookies.get("limbus_admin")
        return found is not None and secrets.compare_digest(
            found.value.encode(), self.server.community.admin_cookie_value.encode())

    def route(self):
        self.admin_cookie_header = None
        try:
            parsed = urlsplit(self.path)
            require(parsed.path.startswith(PREFIX + "/"), "接口不存在", 404)
            path = parsed.path[len(PREFIX):]
            query = parse_qs(parsed.query, max_num_fields=16, errors="strict", keep_blank_values=path == "/admin")
            require(all(len(items) == 1 for items in query.values()), "请勿重复传递查询参数")
            q = {key: values[0] for key, values in query.items()}
            token = ""
            auth = self.headers.get("Authorization")
            if auth is not None:
                match = re.fullmatch(r"Bearer ([a-zA-Z0-9_-]{43})", auth, re.ASCII | re.I)
                require(match and len(self.headers.get_all("Authorization")) == 1, "登录凭据无效", 401)
                token = match[1]
            admin_page = self.command == "GET" and path == "/admin"
            admin_post = self.command == "POST" and path in ("/admin/login", "/admin/logout")
            if admin_post:
                require(self.headers.get_content_type() == "application/json", "请提交 JSON 数据", 415)
            # An explicit bookmark token must be checked even when the browser has a valid cookie.
            admin = q.get("token", self.headers.get("X-Admin-Token")) if admin_page else (
                self.headers.get("X-Admin-Token", q.get("token")))
            cookie_admin = admin is None and (admin_page or path.startswith("/admin/")) and self.valid_admin_cookie()
            result = self.server.community.dispatch(self.command, path, q, self.body(path), client_ip(self), token,
                                                    admin, cookie_admin=cookie_admin)
            if (admin_page and "token" in q) or admin_post:
                logout = path == "/admin/logout"
                value = "" if logout else self.server.community.admin_cookie_value
                lifetime = 0 if logout else 30 * 86400
                self.admin_cookie_header = (f"limbus_admin={value}; Path={PREFIX}/admin; Max-Age={lifetime}; "
                                            "HttpOnly; Secure; SameSite=Strict")
            if isinstance(result, AudioFile):
                self.send_audio(result)
            elif isinstance(result, tuple):
                self.send_body(200, result[0], result[1])
            else:
                self.send_body(200, {"ok": True, **result})
        except Problem as exc:
            self.send_body(exc.status, dict(ok=False, error=str(exc)))
            if exc.status == 413:
                # Closing with a full receive buffer can reset the socket on Windows
                # before the peer sees the 413. Discard only a bounded in-flight tail.
                self.close_connection = True
                remaining = min(int(self.headers["Content-Length"]), MAX_POST_BODY + 16384)
                deadline = time.monotonic() + 0.2
                try:
                    self.connection.settimeout(0.05)
                    while remaining and time.monotonic() < deadline:
                        chunk = self.rfile.read1(min(16384, remaining))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                except OSError:
                    pass
        except (ValueError, RecursionError, OverflowError):
            self.send_body(400, dict(ok=False, error="请求格式不正确"))
        except sqlite3.Error:
            self.send_body(503, dict(ok=False, error="数据库暂时不可用，请稍后重试"))
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception:
            self.send_body(500, dict(ok=False, error="服务暂时不可用"))

    do_GET = do_POST = do_DELETE = route


class CommunityServer(ThreadingHTTPServer):
    request_queue_size = 64

    def __init__(self, community, port=18911):
        self.community = community
        self.slots = threading.BoundedSemaphore(48)
        super().__init__(("127.0.0.1", port), Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(12)
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


_PREVIEW_ALLOWED_HOSTS = (
    "itunes.apple.com",
    "audio-ssl.itunes.apple.com",
    "api.deezer.com",
    "cdnt-preview.dzcdn.net",
)
_PREVIEW_ALLOWED_SUFFIXES = (".mzstatic.com", ".dzcdn.net", ".itunes.apple.com")
_PREVIEW_BAD_TOKENS = ("karaoke", "instrumental", "off vocal", "off-vocal", "8-bit", "music box", "piano cover")
_PREVIEW_PAREN_RE = re.compile(r"[\(（\[【][^\)）\]】]{1,80}[\)）\]】]")
_PREVIEW_ARTIST_SPLIT_RE = re.compile(r"\s*(?:/|&|,|、|×|x|vs\.?|feat\.?|ft\.?)\s*", re.I)


def _preview_host_allowed(host):
    h = (host or "").strip().lower().rstrip(".")
    if not h:
        return False
    return h in _PREVIEW_ALLOWED_HOSTS or any(h.endswith(s) for s in _PREVIEW_ALLOWED_SUFFIXES)


def _preview_public_ip_ok(host):
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    for _, _, _, _, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if not ip.is_global:
            return False
    return True


def _preview_normalize_audio_mime(ct, head):
    ct = (ct or "").split(";", 1)[0].strip().lower()
    if ct in ("audio/mp4", "audio/x-m4a", "audio/m4a", "audio/x-m4p", "audio/m4p", "audio/aac", "video/mp4"):
        return "audio/mp4"
    if ct in ("audio/mpeg", "audio/mp3"):
        return "audio/mpeg"
    if head and len(head) >= 12 and head[4:8] == b"ftyp":
        return "audio/mp4"
    if head and (head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)):
        return "audio/mpeg"
    return ""


def _preview_fetch_bytes(url, *, max_bytes, expect_audio=False):
    class _NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    cur = url
    opener = build_opener(_NoRedirect())
    for _ in range(3):
        parsed = urlsplit(cur)
        if parsed.scheme != "https" or not _preview_host_allowed(parsed.hostname):
            return None, ""
        if not _preview_public_ip_ok(parsed.hostname):
            return None, ""
        req = Request(cur, headers={"User-Agent": "WuxianLyric-Community/1.4"})
        try:
            with opener.open(req, timeout=8) as resp:
                code = getattr(resp, "status", 200)
                if code in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("Location", "")
                    if not loc:
                        return None, ""
                    cur = loc
                    continue
                if code != 200:
                    return None, ""
                ct = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                chunks, total = [], 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        return None, ""
                    chunks.append(chunk)
                blob = b"".join(chunks)
                if expect_audio:
                    ct = _preview_normalize_audio_mime(ct, blob[:16])
                    if ct not in ("audio/mpeg", "audio/mp4"):
                        return None, ""
                return blob, ct
        except Exception:
            return None, ""
    return None, ""


def _preview_strip_parens(text):
    cleaned = _PREVIEW_PAREN_RE.sub(" ", text or "")
    return " ".join(cleaned.split()).strip()


def _preview_artist_tokens(artist):
    raw = _preview_strip_parens(artist)
    parts = [compact(p) for p in _PREVIEW_ARTIST_SPLIT_RE.split(raw) if compact(p)]
    full = compact(artist)
    if full and full not in parts:
        parts.insert(0, full)
    return parts


def _preview_match_score(target_title, target_artist, cand_title, cand_artist):
    qt_raw, qt_clean = compact(target_title), compact(_preview_strip_parens(target_title))
    ct_raw, ct_clean = compact(cand_title), compact(_preview_strip_parens(cand_title))
    if not qt_raw or not ct_raw:
        return -1
    if ct_raw == qt_raw or (qt_clean and ct_clean and ct_clean == qt_clean):
        score = 6
    elif (qt_raw in ct_raw or ct_raw in qt_raw
          or (qt_clean and ct_clean and len(min(qt_clean, ct_clean, key=len)) >= 2
              and (qt_clean in ct_clean or ct_clean in qt_clean))):
        score = 4
    else:
        return -1
    qa_tokens = _preview_artist_tokens(target_artist)
    ca_tokens = _preview_artist_tokens(cand_artist)
    ca_full = compact(cand_artist)
    if qa_tokens and ca_full:
        if any(tok == ca_full or tok in ca_tokens for tok in qa_tokens):
            score += 5
        elif any((len(tok) >= 2 and (tok in ca_full or any(tok in ct or ct in tok for ct in ca_tokens if len(ct) >= 2)))
                 for tok in qa_tokens):
            score += 3
        else:
            return -1
    low_t = normalize(target_title)
    low_c = normalize(cand_title + " " + cand_artist)
    for tok in _PREVIEW_BAD_TOKENS:
        if tok in low_c and tok not in low_t:
            score -= 5
    return score


def _preview_build_queries(title, artist):
    t_raw = (title or "").strip()
    t_clean = _preview_strip_parens(t_raw) or t_raw
    a_raw = (artist or "").strip()
    a_parts = [p.strip() for p in _PREVIEW_ARTIST_SPLIT_RE.split(_preview_strip_parens(a_raw)) if p.strip()]
    a_primary = a_parts[0] if a_parts else a_raw
    candidates = [
        " ".join(p for p in (t_raw, a_raw) if p),
        " ".join(p for p in (t_clean, a_primary) if p),
        t_clean,
    ]
    out = []
    for q in candidates:
        q = " ".join(q.split()).strip()
        if q and q not in out:
            out.append(q)
    return out


def resolve_public_preview_audio(title, artist):
    """Resolve official public 30s catalog previews from Apple iTunes or Deezer."""
    queries = _preview_build_queries(title, artist)
    if not queries:
        return None
    # 1) Apple iTunes Search API (official public previewUrl, localized JP/CN/US storefronts)
    best_url, best_score = "", 0
    storefronts = (("JP", "ja_jp"), ("CN", "zh_cn"), ("US", "en_us"))
    for query in queries:
        q_enc = quote(query)
        for country, lang in storefronts:
            raw, _ = _preview_fetch_bytes(
                f"https://itunes.apple.com/search?term={q_enc}&media=music&entity=song&limit=6&country={country}&lang={lang}",
                max_bytes=256 * 1024,
            )
            if not raw:
                continue
            try:
                items = json.loads(raw.decode("utf-8", errors="replace")).get("results") or []
            except Exception:
                items = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                purl = str(item.get("previewUrl") or "").strip()
                if not purl:
                    continue
                sc = _preview_match_score(title, artist, str(item.get("trackName") or ""), str(item.get("artistName") or ""))
                if sc > best_score:
                    best_score, best_url = sc, purl
            if best_score >= 9:
                break
        if best_score >= 8:
            break
    if best_url and best_score >= 4:
        data, mime = _preview_fetch_bytes(best_url, max_bytes=MAX_AUDIO, expect_audio=True)
        if data and mime:
            return data, mime, "itunes-preview"

    # 2) Deezer Public Search API (official public preview MP3)
    best_url, best_score = "", 0
    for query in queries[:2]:
        raw, _ = _preview_fetch_bytes(f"https://api.deezer.com/search?q={quote(query)}&limit=6", max_bytes=256 * 1024)
        if not raw:
            continue
        try:
            items = json.loads(raw.decode("utf-8", errors="replace")).get("data") or []
        except Exception:
            items = []
        for item in items:
            if not isinstance(item, dict):
                continue
            purl = str(item.get("preview") or "").strip()
            if not purl:
                continue
            art = item.get("artist")
            art_name = art.get("name", "") if isinstance(art, dict) else ""
            sc = _preview_match_score(title, artist, str(item.get("title") or ""), str(art_name))
            if sc > best_score:
                best_score, best_url = sc, purl
        if best_score >= 8:
            break
    if best_url and best_score >= 4:
        data, mime = _preview_fetch_bytes(best_url, max_bytes=MAX_AUDIO, expect_audio=True)
        if data and mime:
            return data, mime, "deezer-preview"
    return None


if __name__ == "__main__":
    os.umask(0o077)
    enable_preview = os.environ.get("COMMUNITY_PREVIEW_AUDIO", "1").strip() != "0"
    resolver = resolve_public_preview_audio if enable_preview else None
    with CommunityServer(Community(audio_resolver=resolver)) as server:
        server.serve_forever()
