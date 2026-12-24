"""Offline HTTP/SQLite tests. Only use temporary directories and an ephemeral loopback port."""
import base64
import hashlib
import http.client
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from unittest.mock import patch

import limbus_community_server as api


def timestamp(day):
    return int(datetime.fromisoformat(day).replace(tzinfo=api.CST).timestamp())


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {"COMMUNITY_DATA_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        code = patch.object(api, "make_code", return_value="A7K3")
        code.start()
        self.addCleanup(code.stop)
        self.now = timestamp("2026-11-30T23:50:00")
        self.app = api.Community(clock=lambda: self.now)
        self.server = api.CommunityServer(self.app, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        self.ip = "192.0.2.1"
        self.admin = "?token=" + self.app.admin_token

    def stop(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def request(self, method, path, data=None, token=None, expected=200, ip=None, page=False, extra=None):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=10)
        headers = {"X-Real-IP": ip or self.ip, "Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        if extra:
            headers.update(extra)
        payload = json.dumps(data, ensure_ascii=False).encode() if data is not None else None
        try:
            conn.request(method, api.PREFIX + path, payload, headers)
            res = conn.getresponse()
            body = res.read().decode()
            self.assertEqual(expected, res.status, body[:300])
            self.assertEqual("no-store", res.getheader("Cache-Control"))
            self.assertEqual("no-referrer", res.getheader("Referrer-Policy"))
            self.assertEqual("nosniff", res.getheader("X-Content-Type-Options"))
            self.set_cookie = res.getheader("Set-Cookie")
            if page:
                return body, res.getheader("Content-Security-Policy")
            result = json.loads(body)
            self.assertEqual(result["ok"], expected == 200, result)
            return result
        finally:
            conn.close()

    def action(self, action, expected=200, **args):
        return self.request("POST", "/admin/action" + self.admin, dict(action=action, **args), expected=expected)

    def registration(self, name, password="Music1234", ip=None):
        cap = self.request("GET", "/captcha", ip=ip)
        self.assertEqual(cap["expires_in"], 180)
        self.assertTrue(ET.fromstring(cap["svg"]).tag.endswith("svg"))
        self.assertNotIn("A7K3", cap["svg"])
        return dict(username=name, password=password, captcha_id=cap["captcha_id"], captcha_code="a7k3")

    def register(self, name, ip=None, expected=200):
        return self.request("POST", "/auth/register", self.registration(name, ip=ip), expected=expected, ip=ip)

    def post(self, user, title="星光", expected=200, **fields):
        data = dict(song_title=title, artist="小星", platform="网易云音乐", comment="值得听一听的旋律", tags=["摇滚"])
        data.update(fields)
        return self.request("POST", "/posts", data, user["token"], expected)

    def like(self, user, pid, expected=200, ip=None):
        return self.request("POST", f"/posts/{pid}/like", {}, user["token"], expected, ip)

    def test_storage_one_use_captcha_expiry_and_registration(self):
        with self.app.transaction() as db:
            self.assertEqual("wal", db.execute("PRAGMA journal_mode").fetchone()[0])
            self.assertEqual(1, db.execute("PRAGMA foreign_keys").fetchone()[0])
            self.assertEqual(5000, db.execute("PRAGMA busy_timeout").fetchone()[0])
        if os.name != "nt":
            self.assertEqual(0o600, (self.app.path.parent / "admin_token.txt").stat().st_mode & 0o777)
        account = self.registration("星空Cat")
        self.request("POST", "/auth/register", dict(account, captcha_code="wrong"), expected=400)
        self.request("POST", "/auth/register", account, expected=400)
        expired = self.registration("星空Cat")
        self.now += 180
        self.request("POST", "/auth/register", expired, expected=400)
        for pwd in ("bad123", "onlyletters", "0123456789", "a1" * 33):
            self.request("POST", "/auth/register", self.registration("用户", pwd), expected=400)
        self.register("<script>", expected=400)
        data = self.registration("星空Cat")
        user = self.request("POST", "/auth/register", data)
        self.request("POST", "/auth/register", data, expected=400)
        self.register("星空CAT", expected=409)
        self.register("用户2")
        self.register("用户3")
        self.register("用户4", expected=429)
        with self.app.transaction() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (user["user"]["id"],)).fetchone()
            self.assertEqual(16, len(row["salt"]))
            self.assertEqual(hashlib.scrypt(b"Music1234", salt=row["salt"], n=16384, r=8, p=1, dklen=32),
                             row["password_hash"])
            token = db.execute("SELECT token_hash FROM sessions WHERE user_id=?", (row["id"],)).fetchone()[0]
            self.assertEqual(hashlib.sha256(user["token"].encode()).digest(), token)
        self.now += 86400
        self.register("用户4")

    def test_lockout_login_password_change_and_revocation(self):
        original = self.register("Listener")["token"]
        data = dict(username="LISTENER", password="Music1234")
        for index in range(5):
            self.request("POST", "/auth/login", dict(data, password="incorrect"), expected=401 if index < 4 else 429)
        self.request("POST", "/auth/login", data, expected=429)
        self.request("POST", "/auth/login", data, ip="192.0.2.2")
        self.now += 901
        token = self.request("POST", "/auth/login", data)["token"]
        self.request("POST", "/auth/password", dict(old_password="wrong", new_password="Another1"), token, 403)
        self.request("POST", "/auth/password", dict(old_password=data["password"], new_password="Another1"), token)
        self.request("GET", "/me", token=original, expected=401)
        self.request("GET", "/me", token=token)
        self.request("POST", "/auth/login", data, expected=401)
        new = self.request("POST", "/auth/login", dict(data, password="Another1"))["token"]
        self.request("POST", "/auth/logout", token=token)
        self.request("GET", "/me", token=token, expected=401)
        self.now += api.SESSION_TTL
        self.request("GET", "/me", token=new, expected=401)

    def test_atomic_likes_and_same_ip_limit(self):
        owner = self.register("作者")
        voters = [self.register(f"听众{i}", ip=f"192.0.2.{10+i}") for i in range(3)]
        pid = self.post(owner)["id"]
        self.like(owner, pid, 400)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda u: self.like(u, pid), voters[:2]))
        self.assertEqual([1, 2], sorted(x["like_count"] for x in results))
        self.like(voters[2], pid, 429)
        post = self.request("GET", "/posts?tab=hot", token=voters[1]["token"])["posts"][0]
        self.assertTrue(post["liked"])
        self.assertEqual(2, post["like_count"])
        self.assertFalse(self.like(voters[0], pid)["liked"])
        self.like(voters[2], pid, 429)
        self.assertEqual(2, self.like(voters[0], pid)["like_count"])
        self.assertEqual(3, self.like(voters[2], pid, ip="192.0.2.5")["like_count"])

    def test_moderation_reports_pin_and_delete(self):
        owner, reader = self.register("作者"), self.register("读者")
        self.post(owner, comment="来试试博 彩", expected=400)
        self.post(owner, lyric_quote="https://example.com", expected=400)
        self.post(owner, platform="unknown", expected=400)
        pid = self.post(owner, "First")["id"]
        self.post(owner, "first", expected=409)
        self.post(owner, "Second")
        self.action("pin", post_id=pid, enabled=True)
        self.assertEqual(pid, self.request("GET", "/posts")["posts"][0]["id"])
        self.assertEqual(1, len(self.request("GET", "/posts?q=FiRsT&tag=%E6%91%87%E6%BB%9A")["posts"]))
        self.request("DELETE", f"/posts/{pid}", token=reader["token"], expected=403)
        path = f"/posts/{pid}/comments"
        self.action("set_words", words=["虚假推广"])
        self.request("POST", path, {"content": "虚假推广"}, reader["token"], 400)
        self.request("POST", path, {"content": "www.example.com"}, reader["token"], 400)
        cid = self.request("POST", path, {"content": "一起听吧"}, reader["token"])["id"]
        self.assertEqual(cid, self.request("GET", path)["comments"][0]["id"])
        reason = dict(target_type="comment", target_id=cid, reason="不符合社区规则")
        rid = self.request("POST", "/reports", reason, owner["token"])["id"]
        self.request("POST", "/reports", reason, owner["token"], 409)
        self.action("resolve_report", report_id=rid, resolution="delete")
        self.assertEqual([], self.request("GET", path)["comments"])
        self.assertEqual(0, self.request("GET", "/posts")["posts"][0]["comment_count"])
        self.action("hide", post_id=pid, enabled=True)
        self.request("GET", path, expected=404)
        self.action("hide", post_id=pid, enabled=False)
        self.action("set_admin", user_id=reader["user"]["id"], enabled=True)
        self.request("DELETE", f"/posts/{pid}", token=reader["token"])
        self.assertEqual([], self.request("GET", "/posts?q=first")["posts"])
        self.action("delete_post", post_id=pid, expected=404)

    def test_awards_freeze_at_cst_boundary_and_never_duplicate(self):
        # At 00:00 on Monday 2026-06-01 a week and a month end together.
        self.now = timestamp("2026-05-31T23:50:00")
        a, b, c = (self.register(x) for x in ("推荐者A", "推荐者B", "推荐者C"))
        pa, pb, pc = (self.post(u)["id"] for u in (a, b, c))
        self.like(b, pa)
        self.like(c, pa)
        self.like(a, pb)
        self.like(a, pc)
        for period in ("week", "month"):
            board = self.request("GET", "/leaderboard?period=" + period)
            self.assertEqual(pa, board["top_posts"][0]["id"])
            self.assertEqual(pa, board["top_recommenders"][0]["best_post"]["id"])
        self.now = timestamp("2026-06-01T00:00:00")
        self.like(b, pa)
        self.like(c, pb)
        weekly = self.request("GET", "/leaderboard?period=week")
        self.assertEqual([], weekly["top_posts"])
        self.assertEqual([2, 1, 1], [r["like_count"] for r in weekly["last_winners"]])
        self.assertEqual(["gold", "rose", "rose"], [r["title"]["style"] for r in weekly["last_winners"]])
        monthly = self.request("GET", "/leaderboard?period=month")
        self.assertEqual(["mythic", "violet", "violet"], [r["title"]["style"] for r in monthly["last_winners"]])
        me = self.request("GET", "/me", token=a["token"])
        self.assertEqual("mythic", me["current_title"]["style"])
        self.assertEqual(2, len(me["titles"]))
        self.assertEqual(0, self.action("settle")["awarded"])
        api.Community(self.tmp.name, clock=lambda: self.now)
        with self.app.transaction() as db:
            self.assertEqual(6, db.execute("SELECT count(*) FROM leaderboard_awards").fetchone()[0])

    def test_startup_settles_and_preserves_equipped_title(self):
        owner, listener = self.register("作者"), self.register("听众")
        pid = self.post(owner)["id"]
        self.like(listener, pid)
        tid = self.action("create_title", name="特邀听众", style="mint")["title_id"]
        self.action("grant_title", user_id=owner["user"]["id"], title_id=tid)
        self.now = timestamp("2026-12-01T00:00:00")
        api.Community(self.tmp.name, clock=lambda: self.now)
        me = self.request("GET", "/me", token=owner["token"])
        self.assertEqual(tid, me["current_title"]["id"])
        self.assertEqual(2, len(me["titles"]))
        self.assertEqual(0, self.action("settle", period="month")["awarded"])

    def test_admin_bookmark_cookie_login_logout(self):
        login, csp = self.request("GET", "/admin", page=True)
        self.assertIn("社区管理登录", login)
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("innerHTML", login)
        self.assertNotIn(self.app.admin_token, login)
        self.request("GET", "/admin/data", expected=403)
        self.request("GET", "/admin" + self.admin, page=True)
        cookie = "limbus_admin=" + self.app.admin_cookie_value
        self.assertEqual(self.set_cookie, cookie + "; Path=/app/api/community/admin; Max-Age=2592000; HttpOnly; Secure; SameSite=Strict")
        self.assertNotIn(self.app.admin_token, self.set_cookie)
        headers = {"Cookie": cookie}
        page, _ = self.request("GET", "/admin", page=True, extra=headers)
        self.assertIn("退出管理", page)
        self.request("GET", "/admin/data", extra=headers)
        self.request("GET", "/admin?token=wrong", extra=headers, expected=403)
        self.request("POST", "/admin/logout", {}, extra=headers)
        self.assertIn("Max-Age=0", self.set_cookie)
        self.request("POST", "/admin/login", {"token": self.app.admin_token})
        self.assertTrue(self.set_cookie.startswith(cookie + ";"))
        for _ in range(9):
            self.request("POST", "/admin/login", {"token": "wrong"}, expected=403)
        self.request("POST", "/admin/login", {"token": "wrong"}, expected=429)

    def test_admin_dashboard_workshop_and_ban(self):
        self.request("GET", "/admin?token=no", expected=403)
        self.request("POST", "/admin/action", {"action": "settle"}, expected=403)
        page, csp = self.request("GET", "/admin" + self.admin, page=True)
        self.assertIn("酷炫头衔工坊", page)
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn(self.app.admin_token, page)
        self.assertNotIn("innerHTML", page)
        user = self.register("DJ小鱼")
        token, uid = user["token"], user["user"]["id"]
        self.request("POST", "/me/title", dict(title_id=1), token, 403)
        self.action("create_title", name="测试", style="bad", expected=400)
        tid = self.action("create_title", name="月光领航员", icon="🌙", style="prism", description="测试")["title_id"]
        self.action("grant_title", title_id=tid, user_id=uid)
        self.action("edit_title", title_id=tid, name="星海领航员", icon="⭐", style="mint")
        self.assertEqual("星海领航员", self.request("GET", "/me", token=token)["current_title"]["name"])
        self.request("POST", "/me/title", dict(title_id=None), token)
        self.assertIsNone(self.request("GET", "/me", token=token)["user"]["title"])
        self.request("POST", "/me/title", dict(title_id=tid), token)
        pid = self.post(user)["id"]
        self.assertEqual("mint", self.request("GET", "/posts")["posts"][0]["author"]["title"]["style"])
        self.action("revoke_title", title_id=tid, user_id=uid)
        self.assertIsNone(self.request("GET", "/me", token=token)["current_title"])
        self.action("mute", user_id=uid, hours=1)
        self.post(user, "第二首", expected=403)
        self.action("mute", user_id=uid, hours=0)
        self.action("delete_post", post_id=pid)
        self.assertEqual([], self.request("GET", "/posts")["posts"])
        self.action("ban", user_id=uid, enabled=True)
        self.request("GET", "/me", token=token, expected=401)
        self.request("POST", "/auth/login", dict(username="dj小鱼", password="Music1234"), expected=403)
        self.action("ban", user_id=uid, enabled=False)
        for section in ("titles", "users", "posts", "comments", "reports", "boards", "audit", "words"):
            response = self.request("GET", "/admin/data?section=" + section, extra={"X-Admin-Token": self.app.admin_token})
            self.assertEqual(response["stats"]["users"], 1)
            self.assertNotIn("password_hash", str(response))
            if section == "audit":
                self.assertGreaterEqual(len(response["items"]), 8)

    cover_png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="

    def check_cover(self, path, raw, mime="image/png", admin=False):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            headers = {"X-Admin-Token": self.app.admin_token} if admin else {}
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Type"), mime)
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(response.getheader("Content-Security-Policy"), "default-src 'none'")
            self.assertEqual(response.getheader("Cache-Control"), "no-store" if admin else "public, max-age=600")
            self.assertEqual(response.read(), raw)
        finally:
            conn.close()

    def test_cover_migration_visibility_and_boards(self):
        owner = self.register("封面乐友")
        self.post(owner, "旧帖")
        with self.app.transaction(True) as db:
            db.execute("DROP VIEW post_cards")
            db.execute("ALTER TABLE posts DROP COLUMN cover_ext")
            db.execute("ALTER TABLE posts DROP COLUMN cover_ver")
            db.execute("CREATE VIEW post_cards AS SELECT id FROM posts")
        api.Community(clock=lambda: self.now)
        self.assertEqual(self.request("GET", "/posts")["posts"][0]["cover_url"], "")
        pid = self.post(owner, "新帖", cover_b64="data:image/png;base64," + self.cover_png)["id"]
        url = f"{api.PREFIX}/cover/{pid}?v={self.now}"
        for path in ("/posts", "/posts?tab=hot", "/leaderboard?period=week", "/leaderboard?period=month"):
            data = self.request("GET", path)
            post = next(p for p in data.get("posts", data.get("top_posts")) if p["id"] == pid)
            self.assertEqual(post["cover_url"], url)
            self.assertNotIn("cover_ext", post)
        raw = base64.b64decode(self.cover_png)
        self.check_cover(url, raw)
        self.assertEqual(self.request("GET", "/admin/data" + self.admin + "&section=posts")["items"][0]["cover_url"], url)
        self.action("hide", post_id=pid, enabled=True)
        self.request("GET", f"/cover/{pid}", expected=404)
        self.request("GET", f"/admin/cover/{pid}", expected=403)
        self.check_cover(f"{api.PREFIX}/admin/cover/{pid}", raw, admin=True)
        self.action("hide", post_id=pid, enabled=False)
        self.check_cover(url, raw)

    def test_cover_restrictions_and_transaction_cleanup(self):
        owner = self.register("图片安全")
        for invalid in ("!bad", "data:image/webp;base64," + self.cover_png,
                        base64.b64encode(b"<svg onload='alert(1)'/>").decode(),
                        base64.b64encode(b"\xff\xd8\xff" + bytes(api.MAX_COVER - 2)).decode()):
            self.post(owner, cover_b64=invalid, expected=400)
        self.post(owner, cover_b64="A" * api.MAX_POST_BODY, expected=413)
        self.request("GET", "/cover/../admin_token.txt", expected=400)
        self.request("GET", "/cover/0", expected=400)
        with self.app.transaction(True) as db:
            db.execute("""CREATE TRIGGER fail_cover BEFORE INSERT ON post_tags
                BEGIN SELECT RAISE(ABORT,'forced tag failure'); END""")
        self.post(owner, cover_b64=self.cover_png, expected=503)
        self.assertFalse(list(self.app.covers.iterdir()))
        self.assertFalse(self.request("GET", "/posts")["posts"])
        with self.app.transaction(True) as db:
            db.execute("DROP TRIGGER fail_cover")
        raw = b"\xff\xd8\xff" + bytes(api.MAX_COVER - 3)
        pid = self.post(owner, cover_b64=base64.b64encode(raw).decode())["id"]
        self.check_cover(f"{api.PREFIX}/cover/{pid}", raw, "image/jpeg")
        with self.app.transaction(True) as db:
            db.execute("UPDATE posts SET cover_ext=? WHERE id=?", ("../../admin_token.txt", pid))
        self.request("GET", f"/cover/{pid}", expected=404)

    def test_cover_cleanup_on_all_delete_paths(self):
        owner, reader = self.register("投稿作者"), self.register("普通听众")
        for mode in ("owner", "admin", "report"):
            pid = self.post(owner, mode, cover_b64=self.cover_png)["id"]
            path = self.app.covers / f"p_{pid}.png"
            self.request("DELETE", f"/posts/{pid}", token=reader["token"], expected=403)
            self.assertTrue(path.is_file())
            if mode == "owner":
                self.request("DELETE", f"/posts/{pid}", token=owner["token"])
            elif mode == "admin":
                self.action("delete_post", post_id=pid)
            else:
                rid = self.request("POST", "/reports", dict(target_type="post", target_id=pid,
                                   reason="封面不合适"), reader["token"])["id"]
                self.action("resolve_report", report_id=rid, resolution="delete")
            self.assertFalse(path.exists())
            self.request("GET", f"/cover/{pid}", expected=404)

    def test_avatar_migration_and_public_cards(self):
        user = self.register("旧版乐友")
        token = user["token"]
        pid = self.post(user)["id"]
        with self.app.transaction(True) as db:
            db.execute("DROP VIEW post_cards")
            db.execute("DROP VIEW authors")
            db.execute("ALTER TABLE users DROP COLUMN avatar_ext")
            db.execute("ALTER TABLE users DROP COLUMN avatar_ver")
            db.execute("CREATE VIEW authors AS SELECT id AS author_id FROM users")
            db.execute("CREATE VIEW post_cards AS SELECT author_id FROM authors")
        api.Community(clock=lambda: self.now)
        self.assertEqual(self.request("GET", "/me", token=token)["user"]["avatar_url"], "")
        png = b"\x89PNG\r\n\x1a\n" + bytes(40000)
        data = self.request("POST", "/me/avatar", {"image_b64": base64.b64encode(png).decode()}, token)
        url = data["user"]["avatar_url"]
        self.assertEqual(url, f"{api.PREFIX}/avatar/{user['user']['id']}?v={self.now}")
        self.request("POST", f"/posts/{pid}/comments", {"content": "好听"}, token)
        self.like(self.register("路过的乐友"), pid)
        self.assertEqual(self.request("GET", "/posts")["posts"][0]["author"]["avatar_url"], url)
        self.assertEqual(self.request("GET", f"/posts/{pid}/comments")["comments"][0]["author"]["avatar_url"], url)
        self.assertEqual(self.request("GET", "/leaderboard")["top_recommenders"][0]["author"]["avatar_url"], url)

    def test_avatar_formats_read_reset_and_moderation(self):
        user = self.register("头像测试")
        uid, token = user["user"]["id"], user["token"]
        path = f"/avatar/{uid}"
        self.request("GET", path, expected=404)
        for i, (mime, raw) in enumerate((("image/png", b"\x89PNG\r\n\x1a\n123"),
                                         ("image/jpeg", b"\xff\xd8\xff123"),
                                         ("image/webp", b"RIFF1234WEBP5678"))):
            post = {"image_b64": f"data:{mime};base64," + base64.b64encode(raw).decode()}
            user = self.request("POST", "/me/avatar", post, token)["user"]
            self.assertEqual(user["avatar_url"], api.PREFIX + path + f"?v={self.now+i}")
            self.assertEqual(len(list(self.app.avatars.iterdir())), 1)
            conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
            try:
                conn.request("GET", user["avatar_url"])
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader("Content-Type"), mime)
                self.assertEqual(response.getheader("Content-Security-Policy"), "default-src 'none'")
                self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
                self.assertEqual(response.getheader("Cache-Control"), "public, max-age=300")
                self.assertEqual(response.read(), raw)
            finally:
                conn.close()
        self.assertFalse(self.request("DELETE", "/me/avatar", token=token)["user"]["avatar_url"])
        self.assertFalse(list(self.app.avatars.iterdir()))
        self.request("POST", "/me/avatar", post, token)
        self.assertTrue(self.request("GET", "/admin/data" + self.admin)["items"][0]["avatar_url"])
        self.action("reset_avatar", user_id=uid)
        self.request("GET", path, expected=404)
        self.assertFalse(list(self.app.avatars.iterdir()))
        with self.app.transaction() as db:
            self.assertEqual(tuple(db.execute("SELECT avatar_ext,avatar_ver FROM users WHERE id=?", (uid,)).fetchone()), ("", 0))
            self.assertEqual(db.execute("SELECT action FROM audit_log ORDER BY id DESC").fetchone()[0], "reset_avatar")

    def test_avatar_limits_and_unsafe_inputs(self):
        user = self.register("图片边界")
        token, uid = user["token"], user["user"]["id"]
        self.request("POST", "/me/avatar", {}, expected=401)
        self.request("GET", "/avatar/../admin_token.txt", expected=400)
        self.request("GET", "/avatar/0", expected=400)
        for raw in (b"<svg onload='alert(1)'/>", b"RIFF1234WAVE", b"\xff\xd8\xff" + bytes(131070)):
            self.request("POST", "/me/avatar", dict(image_b64=base64.b64encode(raw).decode()), token, 400)
        self.request("POST", "/me/avatar", dict(image_b64="!not-base64"), token, 400)
        self.request("POST", "/me/avatar", dict(image_b64="A" * api.MAX_AVATAR_BODY), token, 413)
        self.assertFalse(list(self.app.avatars.iterdir()))
        post = dict(image_b64=base64.b64encode(b"\xff\xd8\xffabc").decode())
        for _ in range(10):
            self.request("POST", "/me/avatar", post, token)
        self.request("POST", "/me/avatar", post, token, 429)
        with self.app.transaction(True) as db:
            db.execute("UPDATE users SET avatar_ext=? WHERE id=?", ("../../admin_token.txt", uid))
        self.request("GET", f"/avatar/{uid}", expected=404)

    def test_headers_limits_and_window_expiry(self):
        self.request("POST", "/posts/1/comments", {"content": "X" * api.MAX_BODY}, expected=413)
        self.request("GET", "/posts?page=-1", expected=400)
        self.request("GET", "/posts?q=%27%20OR%201%3D1")
        self.request("GET", "/posts/999/comments", expected=404)
        for i in range(30):
            self.request("GET", "/captcha", extra={"X-Forwarded-For": f"192.0.2.{i}"})
        self.request("GET", "/captcha", expected=429)
        self.now += 600
        self.request("GET", "/captcha")
        for kind, (cap, duration) in api.LIMITS.items():
            with self.app.transaction(True) as db:
                for _ in range(cap):
                    api.throttle(db, kind, "quota", self.now)
                with self.assertRaises(api.Problem) as err:
                    api.throttle(db, kind, "quota", self.now)
                self.assertEqual(err.exception.status, 429)
                api.throttle(db, kind, "quota", self.now + duration)

    def test_platform_allowlist_and_legacy_platform_compatibility(self):
        owner = self.register("平台作者")
        reader = self.register("平台听众")
        allowed = ("网易云音乐", "QQ音乐", "酷狗音乐")
        removed = ("SPlayer-Next", "Spotify", "Apple Music", "其他")

        self.assertEqual(api.PLATFORMS, allowed)
        for index, platform in enumerate(allowed):
            res = self.post(owner, f"支持曲目{index}", platform=platform, expected=200)
            self.assertGreater(res["id"], 0)
        for index, platform in enumerate(removed):
            res = self.post(owner, f"移除曲目{index}", platform=platform, expected=400)
            self.assertIn("不支持的平台", res["error"])

        legacy_platforms = ("其他", "Spotify")
        legacy_ids = {}
        with self.app.transaction(True) as db:
            for index, platform in enumerate(legacy_platforms):
                title = f"历史曲目{index}"
                artist = f"历史歌手{index}"
                comment = f"旧版平台 {platform} 的历史推歌记录"
                song_key = api.compact(title + artist)
                search_text = api.normalize(f"{title} {artist} {comment}")
                pid = db.execute(
                    """INSERT INTO posts(user_id,created_at,song_title,artist,album,platform,tags,
                       lyric_quote,comment,source_client,song_key,search_text)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (owner["user"]["id"], self.now, title, artist, "", platform, "[]",
                     "", comment, "web", song_key, search_text),
                ).lastrowid
                legacy_ids[platform] = pid

        feed = {p["id"]: p for p in self.request("GET", "/posts")["posts"]}
        for platform, pid in legacy_ids.items():
            self.assertIn(pid, feed)
            self.assertEqual(feed[pid]["platform"], platform)

            liked = self.like(reader, pid, expected=200)
            self.assertTrue(liked["liked"])
            self.assertEqual(liked["like_count"], 1)

            cid = self.request("POST", f"/posts/{pid}/comments",
                               {"content": f"兼容评论-{platform}"}, reader["token"], expected=200)["id"]
            comments = self.request("GET", f"/posts/{pid}/comments")["comments"]
            self.assertEqual([c["id"] for c in comments], [cid])
            self.assertEqual(comments[0]["content"], f"兼容评论-{platform}")

        for period in ("week", "month"):
            board = self.request("GET", f"/leaderboard?period={period}")
            top_posts = {p["id"]: p for p in board["top_posts"]}
            for platform, pid in legacy_ids.items():
                self.assertIn(pid, top_posts)
                self.assertEqual(top_posts[pid]["platform"], platform)
                self.assertEqual(top_posts[pid]["like_count"], 1)
            self.assertEqual(board["top_recommenders"][0]["author"]["id"], owner["user"]["id"])
            self.assertEqual(board["top_recommenders"][0]["like_count"], len(legacy_ids))

        admin_posts = {p["id"] for p in self.request("GET", "/admin/data" + self.admin + "&section=posts")["items"]}
        for pid in legacy_ids.values():
            self.assertIn(pid, admin_posts)


if __name__ == "__main__":
    unittest.main()
