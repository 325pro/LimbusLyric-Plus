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
from unittest.mock import Mock, patch

from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import limbus_community_server as api
from community_netease_sync import NeteasePlaylistSyncer, render_qr_svg, resolve_track_platform_ids


def timestamp(day):
    return int(datetime.fromisoformat(day).replace(tzinfo=api.CST).timestamp())


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {"COMMUNITY_DATA_DIR": self.tmp.name,
                                     "ADMIN_AUTHORIZED_KEYS": str(Path(self.tmp.name) / "authorized_keys")})
        env.start()
        self.addCleanup(env.stop)
        code = patch.object(api, "make_code", return_value="A7K3")
        code.start()
        self.addCleanup(code.stop)
        self.now = timestamp("2026-11-30T23:50:00")
        self.app = api.Community(track_resolver=None, clock=lambda: self.now)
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
            conn.request(method, path if path.startswith("/app/") else api.PREFIX + path, payload, headers)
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
            self.assertEqual(board["top_recommenders"][0]["best_post"]["cover_url"], "")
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
        api.Community(self.tmp.name, track_resolver=None, clock=lambda: self.now)
        with self.app.transaction() as db:
            self.assertEqual(6, db.execute("SELECT count(*) FROM leaderboard_awards").fetchone()[0])

    def test_startup_settles_and_preserves_equipped_title(self):
        owner, listener = self.register("作者"), self.register("听众")
        pid = self.post(owner)["id"]
        self.like(listener, pid)
        tid = self.action("create_title", name="特邀听众", style="mint")["title_id"]
        self.action("grant_title", user_id=owner["user"]["id"], title_id=tid)
        self.now = timestamp("2026-12-01T00:00:00")
        api.Community(self.tmp.name, track_resolver=None, clock=lambda: self.now)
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
        cookie = self.set_cookie.split(";", 1)[0]
        self.assertRegex(cookie, r"^limbus_admin=[A-Za-z0-9_-]{43}$")
        self.assertEqual(self.set_cookie, cookie + "; Path=/app/; Max-Age=2592000; HttpOnly; Secure; SameSite=Strict")
        self.assertNotIn(self.app.admin_token, self.set_cookie)
        headers = {"Cookie": cookie}
        page, _ = self.request("GET", "/admin", page=True, extra=headers)
        self.assertIn("退出管理", page)
        self.request("GET", "/admin/data", extra=headers)
        self.request("GET", "/admin?token=wrong", extra=headers, expected=403)
        self.request("POST", "/admin/logout", {}, extra=headers)
        self.assertIn("Max-Age=0", self.set_cookie)
        self.request("POST", "/admin/login", {"token": self.app.admin_token})
        self.assertFalse(self.set_cookie.startswith(cookie + ";"))
        self.request("GET", "/admin/data", extra=headers, expected=403)
        for _ in range(9):
            self.request("POST", "/admin/login", {"token": "wrong"}, expected=403)
        self.request("POST", "/admin/login", {"token": "wrong"}, expected=429)

    def test_ed25519_login_and_revocation(self):
        key = Ed25519PrivateKey.generate()
        other = Ed25519PrivateKey.generate()
        public = key.public_key().public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH).decode()
        path = Path(self.tmp.name) / "authorized_keys"
        path.write_text('# ignored\ncommand="echo test",restrict ' + public + ' phone\nssh-ed25519 bad\n',
                        encoding="utf-8")
        self.app = self.server.community = api.Community(self.tmp.name, clock=lambda: self.now,
                                                        track_resolver=None, authorized_keys_path=path)
        self.request("POST", "/admin/login", {"token": self.app.admin_token}, expected=403)
        self.request("GET", "/admin/data" + self.admin, expected=403)

        def challenge():
            return self.request("POST", "/app/admin/auth/challenge", {})

        def signed(c, signer):
            sig = signer.sign(c["challenge"].encode())
            return dict(challenge_id=c["challenge_id"], signature_b64=base64.urlsafe_b64encode(sig).decode().rstrip("="))

        verify = "/admin/auth/verify"
        first = challenge()
        self.assertEqual(first["key_count"], 1)
        self.assertEqual(first["expires_in"], 120)
        proof = signed(first, key)
        result = self.request("POST", verify, proof)
        cookie = {"Cookie": self.set_cookie.split(";", 1)[0]}
        self.assertEqual(result["key_label"], "phone")
        self.assertNotIn("_session", result)
        self.request("GET", "/app/admin/data", extra=cookie)
        self.request("POST", verify, proof, expected=403)
        self.request("POST", "/app/admin/logout", {}, extra=cookie)
        self.request("GET", "/admin/data", extra=cookie, expected=403)
        with self.app.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM admin_sessions").fetchone()[0], 0)
        bad = challenge()
        self.request("POST", verify, signed(bad, other), expected=403)
        self.request("POST", verify, signed(bad, key), expected=403)
        old = challenge()
        self.now += 120
        self.request("POST", verify, signed(old, key), expected=403)

        def string(buf):
            return len(buf).to_bytes(4, "big") + buf

        for algorithm in (b"sha256", b"sha512"):
            c = challenge()
            fields = string(b"wuxian-admin") + string(b"") + string(algorithm)
            hashed = hashlib.new(algorithm.decode(), c["challenge"].encode()).digest()
            signature = key.sign(b"SSHSIG" + fields + string(hashed))
            public_blob = base64.b64decode(public.split()[1])
            blob = (b"SSHSIG\x00\x00\x00\x01" + string(public_blob) + fields
                    + string(string(b"ssh-ed25519") + string(signature)))
            armor = ("-----BEGIN SSH SIGNATURE-----\n" + base64.encodebytes(blob).decode()
                     + "-----END SSH SIGNATURE-----")
            result = self.request("POST", verify, dict(challenge_id=c["challenge_id"], sshsig_armor=armor))
            self.assertEqual(result["key_fp"], first["fingerprints"][0])

    def test_archives_backfill_freeze_and_binding(self):
        author, voter = self.register("归档作者"), self.register("归档听众")
        pid = self.post(author)["id"]
        self.like(voter, pid)
        old = self.now
        self.now = timestamp("2026-12-08T00:05:00")
        self.like(voter, pid)  # A later withdrawal cannot invalidate the settled week/month vote.
        self.now = timestamp("2027-02-01T00:00:00")
        with self.app.transaction(True) as db:
            db.execute("DELETE FROM playlist_archives")
        resolver = Mock(return_value={"netease_song_id": "12345", "qq_songmid": "Qsample"})
        self.app = self.server.community = api.Community(self.tmp.name, clock=lambda: self.now,
                                                        track_resolver=resolver)
        worker = self.app._worker
        if worker:
            worker.join(timeout=3)
            self.assertFalse(worker.is_alive())
        resolver.assert_called_once_with("星光", "小星")
        for period in ("week", "month"):
            aid = f"{period}-{api.period_bounds(period, old)[0]}"
            route = f"/leaderboard?period={period}&archive={aid}"
            board = self.request("GET", route)
            self.assertEqual(board["selected_archive"], aid)
            self.assertIn(aid, [a["id"] for a in board["archives"] if a["frozen"]])
            self.assertTrue(board["archives"][0]["is_current"])
            self.assertEqual(board["top_posts"][0]["like_count"], 1)
            self.assertEqual(board["top_recommenders"][0]["like_count"], 1)
            playlist = board["playlist"]
            self.assertTrue(playlist["frozen"])
            track = playlist["tracks"][0]
            self.assertEqual((track["netease_song_id"], track["qq_songmid"]), ("12345", "Qsample"))
            self.assertIn("星光", self.get_media(route + "&format=txt")[1].decode())
            self.action("archive_set_netease_id", archive_id=aid, netease_playlist_id="91" if period == "week" else "92")
            self.action("archive_rebuild", archive_id=aid)
            self.assertTrue(self.request("GET", route)["playlist"]["netease_playlist_id"])
        self.action("hide", post_id=pid, enabled=True)
        self.assertEqual(self.request("GET", route)["playlist"]["tracks"], [track])

    def test_netease_incremental_sync_and_circuit(self):
        client = NeteasePlaylistSyncer(self.tmp.name)
        with patch.object(client, "_weapi") as call:
            client.sync_archive_playlist("本周", ["123"])
            call.assert_not_called()
            call.return_value = {"code": 200, "profile": {"nickname": "bot", "userId": 11}}
            state = client.save_manual_cookie("private-test-cookie")
            self.assertNotIn("private-test-cookie", str(state))
            if os.name != "nt":
                self.assertEqual(client.path.stat().st_mode & 0o777, 0o600)
            call.reset_mock()
            call.side_effect = [{"code": 200, "id": 77}, {"code": 200}]
            result = client.sync_archive_playlist("本周", ["123", "456"])
            self.assertEqual((result["playlist_id"], result["synced_count"]), ("77", 2))
            self.assertEqual(call.call_args_list[0].args[0], "playlist/create")
            self.assertEqual(call.call_args_list[0].args[1]["privacy"], 0)
            call.reset_mock()
            detail = {"code": 200, "playlist": {"id": 77, "trackIds": [{"id": 123}, {"id": 456}]}}
            call.side_effect = [detail, {"code": 200}, {"code": 200}]
            client.sync_archive_playlist("本周", ["456", "789"], "77")
            self.assertEqual(call.call_args_list[0].args[0], "v6/playlist/detail")
            changes = [c.args[1] for c in call.call_args_list[1:]]
            self.assertEqual({c["op"]: json.loads(c["trackIds"]) for c in changes}, {"add": [789], "del": [123]})
            call.reset_mock()
            call.side_effect = [detail, {"code": -460}]
            client.sync_archive_playlist("本周", ["456", "123"], "77")
            self.assertEqual(call.call_count, 1)
            client.sync_archive_playlist("本周", ["123"], "77")
            self.assertTrue(client.status()["circuit_open"])
            client.sync_archive_playlist("本周", ["123"], "77")
            self.assertEqual(call.call_count, 2)
            self.assertTrue(NeteasePlaylistSyncer(self.tmp.name).status()["circuit_open"])

    def test_qr_and_resolver(self):
        for size, width in ((45, 37), (70, 41), (80, 45)):
            svg = ET.fromstring(render_qr_svg("x" * size))
            self.assertEqual(svg.tag, "{http://www.w3.org/2000/svg}svg")
            self.assertEqual(svg.attrib["viewBox"], f"0 0 {width} {width}")
        bot = NeteasePlaylistSyncer(self.tmp.name)
        with patch.object(bot, "_weapi", side_effect=[
                {"code": 200, "unikey": "abc123"}, {"code": 801}, {"code": 802},
                {"code": 803, "_cookies": {"MUSIC_U": "secret-data", "__csrf": "test"}},
                {"code": 200, "profile": {"nickname": "bot", "userId": 1}}]):
            qr = bot.qr_start()
            ET.fromstring(qr["qr_svg"])
            for expected in (801, 802, 803):
                res = bot.qr_poll(qr["unikey"])
                self.assertEqual(res["code"], expected)
                self.assertNotIn("secret-data", str(res))
        with patch("community_netease_sync.requests.post") as post, patch("community_netease_sync.requests.get") as get:
            post.return_value.json.return_value = {"req": {"data": {"body": {"song": {"list": [
                {"name": "星光", "singer": [{"name": "小星"}], "mid": "Qsample"}]}}}}}
            get.return_value.json.return_value = {"result": {"songs": [
                {"name": "星光", "artists": [{"name": "错误"}], "id": 11},
                {"name": "星光", "artists": [{"name": "小星"}], "id": 12}]}}
            self.assertEqual(resolve_track_platform_ids("星光", "小星"),
                             dict(netease_song_id="12", qq_songmid="Qsample"))

    def test_feedback_bridge(self):
        root = Path(self.tmp.name) / "feedback"
        root.mkdir()
        (root / "admin_token.txt").write_text("bridge-secret", encoding="utf-8")
        calls = []

        class Feedback(api.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                url = urlsplit(self.path)
                params = parse_qs(url.query)
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                calls.append((url.path, body))
                if url.path == "/app/api/stats":
                    data = {"total": 6, "android": 1, "pc": 2, "linux": 3}
                elif params.get("token") != ["bridge-secret"]:
                    return self.send_error(403)
                elif url.path.endswith("/export"):
                    data = [{"id": 9, "content": "示例反馈", "status": "open", "log_file": "9.log"}]
                elif url.path.endswith("/log"):
                    data = b"log sample"
                else:
                    data = {"ok": True}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(data if isinstance(data, bytes) else json.dumps(data).encode())

            do_POST = do_GET

        with api.ThreadingHTTPServer(("127.0.0.1", 0), Feedback) as service, patch.dict(os.environ, {
                "FEEDBACK_INTERNAL_URL": f"http://127.0.0.1:{service.server_port}", "FEEDBACK_DATA_DIR": str(root)}):
            thread = threading.Thread(target=service.serve_forever, args=(0.02,), daemon=True)
            thread.start()
            try:
                self.get_media("/admin/feedback/log?id=9", status=403)
                self.assertFalse(calls)
                self.request("POST", "/admin/login", {"token": self.app.admin_token})
                headers = {"Cookie": self.set_cookie.split(";", 1)[0]}
                result = self.request("GET", "/admin/data?section=feedback&status=open&q=9", extra=headers)
                self.assertEqual(result["download_stats"]["linux"], 3)
                self.assertEqual(result["items"][0]["id"], 9)
                self.assertNotIn("bridge-secret", str(result))
                meta, raw = self.get_media("/admin/feedback/log?id=9&download=1", **headers)
                self.assertIn(".log", meta["Content-Disposition"])
                self.assertEqual(raw, b"log sample")
                self.request("POST", "/admin/action", dict(action="feedback_done", id=9), extra=headers)
                self.assertEqual(calls[-1], ("/app/api/feedback/action", {"action": "done", "id": 9}))
            finally:
                service.shutdown()
                thread.join()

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
            db.execute("ALTER TABLE posts DROP COLUMN post_type")
            db.execute("ALTER TABLE posts DROP COLUMN cover_ext")
            db.execute("ALTER TABLE posts DROP COLUMN cover_ver")
            db.execute("CREATE VIEW post_cards AS SELECT id FROM posts")
        api.Community(track_resolver=None, clock=lambda: self.now)
        legacy = self.request("GET", "/posts")["posts"][0]
        self.assertEqual(legacy["cover_url"], "")
        self.assertEqual(legacy["post_type"], "song")
        pid = self.post(owner, "新帖", cover_b64="data:image/png;base64," + self.cover_png)["id"]
        self.like(self.register("封面听众"), pid)
        url = f"{api.PREFIX}/cover/{pid}?v={self.now}"
        for path in ("/posts", "/posts?tab=hot", "/leaderboard?period=week", "/leaderboard?period=month"):
            data = self.request("GET", path)
            post = next(p for p in data.get("posts", data.get("top_posts")) if p["id"] == pid)
            self.assertEqual(post["cover_url"], url)
            self.assertNotIn("cover_ext", post)
            if path.startswith("/leaderboard"):
                best = data["top_recommenders"][0]["best_post"]
                self.assertEqual(best["id"], pid)
                self.assertEqual(best["cover_url"], url)
                self.assertEqual(best["platform"], "网易云音乐")
        raw = base64.b64decode(self.cover_png)
        self.check_cover(url, raw)
        self.assertEqual(self.request("GET", "/admin/data" + self.admin + "&section=posts")["items"][0]["cover_url"], url)
        self.action("hide", post_id=pid, enabled=True)
        self.request("GET", f"/cover/{pid}", expected=404)
        self.request("GET", f"/admin/cover/{pid}", expected=403)
        self.check_cover(f"{api.PREFIX}/admin/cover/{pid}", raw, admin=True)
        self.action("hide", post_id=pid, enabled=False)
        self.check_cover(url, raw)

    def test_discussion_channel_and_moderation(self):
        owner, reader = self.register("发帖人"), self.register("评论人")
        song = self.post(owner)["id"]
        raw = b"\xff\xd8\xff" + bytes(api.MAX_DISCUSSION_IMAGE - 3)
        data = dict(post_type="discussion", title="聊聊新专辑", content="分享一下大家的听感",
                    tags=["Album", "讨论"], image_b64=base64.b64encode(raw).decode(), source_client="android")
        pid = self.request("POST", "/posts", data, owner["token"])["id"]
        self.request("POST", "/posts", data, owner["token"], 409)
        self.assertEqual([song], [p["id"] for p in self.request("GET", "/posts?tab=latest")["posts"]])
        self.assertEqual(2, len(self.request("GET", "/posts?post_type=all")["posts"]))
        self.action("pin", post_id=pid, enabled=True)
        self.like(owner, pid, 400)
        self.like(reader, pid)
        path = f"/posts/{pid}/comments"
        cid = self.request("POST", path, {"content": "我也喜欢"}, reader["token"])["id"]
        self.assertEqual(cid, self.request("GET", path)["comments"][0]["id"])
        channel = "/posts?post_type=discussion"
        for tab in ("latest", "hot"):
            items = self.request("GET", channel + f"&tab={tab}&tag=album&q=ALBUM&limit=1&page=1")["posts"]
            self.assertEqual([pid], [p["id"] for p in items])
            post = items[0]
            self.assertEqual(post["post_type"], "discussion")
            for key in ("title", "content", "tags", "source_client"):
                self.assertEqual(post[key], data[key])
            self.assertEqual(post["image_url"], post["cover_url"])
            self.assertTrue(post["pinned"])
            self.assertEqual((post["like_count"], post["comment_count"]), (1, 1))
            self.assertTrue(all(post[k] == "" for k in ("artist", "album", "platform", "lyric_quote")))
        self.check_cover(post["image_url"], raw, "image/jpeg")
        self.request("DELETE", f"/comments/{cid}", token=reader["token"])
        self.assertEqual([], self.request("GET", path)["comments"])
        rid = self.request("POST", "/reports", dict(target_type="post", target_id=pid, reason="请协助查看"),
                           reader["token"])["id"]
        self.action("hide", post_id=pid, enabled=True)
        self.assertEqual([], self.request("GET", channel)["posts"])
        self.request("GET", f"/cover/{pid}", expected=404)
        item = self.request("GET", "/admin/data" + self.admin + "&section=posts")["items"][0]
        self.assertEqual((item["id"], item["post_type"]), (pid, "discussion"))
        self.check_cover(f"{api.PREFIX}/admin/cover/{pid}", raw, "image/jpeg", admin=True)
        self.action("hide", post_id=pid, enabled=False)
        self.action("resolve_report", report_id=rid, resolution="done")
        self.request("DELETE", f"/posts/{pid}", token=owner["token"])
        self.assertEqual([], self.request("GET", channel)["posts"])
        self.assertFalse(list(self.app.covers.iterdir()))

    def test_discussion_limits_and_aliases(self):
        owner = self.register("论坛用户")
        topic = dict(post_type="discussion", song_title="新话题", comment="一起来讨论", cover_b64=self.cover_png)
        for change in (dict(post_type="video"), dict(title="短"), dict(content="短"),
                       dict(content="字" * 2001), dict(tags=["A", "a"]), dict(tags=["a"] * 4),
                       dict(source_client="other"), dict(content="来试试博 彩"),
                       dict(image_b64=base64.b64encode(b"\xff\xd8\xff" + bytes(api.MAX_DISCUSSION_IMAGE)).decode())):
            self.request("POST", "/posts", dict(topic, **change), owner["token"], 400)
        self.request("GET", "/posts?post_type=other", expected=400)
        self.request("POST", "/posts", topic, owner["token"])
        post = self.request("GET", "/posts?post_type=discussion")["posts"][0]
        self.assertTrue(post["image_url"])
        self.assertEqual((post["title"], post["content"]), ("新话题", "一起来讨论"))
        self.action("delete_post", post_id=post["id"])
        self.assertEqual([], self.request("GET", "/posts?post_type=discussion")["posts"])

    def get_media(self, path, status=200, **headers):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            conn.request("GET", api.PREFIX + path, headers=headers)
            response = conn.getresponse()
            raw = response.read()
            self.assertEqual(response.status, status, raw[:200])
            self.assertEqual(int(response.getheader("Content-Length")), len(raw))
            return response.headers, raw
        finally:
            conn.close()

    def test_song_only_boards_playlist_exports_and_awards(self):
        author, poster, voter = (self.register(n) for n in ("推荐作者", "讨论作者", "热心听众"))
        topic = self.post(poster, "讨论话题", post_type="discussion")["id"]
        self.like(author, topic)
        self.like(voter, topic)
        first = self.post(author, "晨光", cover_b64=self.cover_png, album="清晨")["id"]
        self.like(voter, first)
        duplicate = self.post(voter, "晨光", platform="QQ音乐")["id"]
        second = self.post(author, "夜色")["id"]
        for period in ("week", "month"):
            route = "/leaderboard?period=" + period
            board = self.request("GET", route)
            self.assertEqual([first, duplicate, second], [p["id"] for p in board["top_posts"]])
            self.assertEqual([first], [r["best_post"]["id"] for r in board["top_recommenders"]])
            playlist = board["playlist"]
            self.assertEqual(playlist["id"], f"{period}-{board['start_at']}")
            self.assertEqual(playlist["covers"], [board["top_posts"][0]["cover_url"]])
            self.assertEqual((playlist["track_count"], playlist["total_likes"]), (2, 1))
            tracks = playlist["tracks"]
            self.assertEqual([(1, first), (2, second)], [(t["rank"], t["post_id"]) for t in tracks])
            self.assertEqual(tracks[0]["audio_url"], f"{api.PREFIX}/posts/{first}?audio=1")
            self.assertEqual((tracks[0]["album"], tracks[0]["author_name"]), ("清晨", "推荐作者"))
            headers, raw = self.get_media(route + "&format=txt")
            self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")
            self.assertEqual(raw.decode().splitlines(), ["晨光 - 小星", "夜色 - 小星"])
            _, m3u = self.get_media(route + "&format=m3u")
            self.assertEqual(m3u.decode().splitlines(), ["#EXTM3U", "#EXTINF:-1,晨光 - 小星",
                             tracks[0]["audio_url"], "#EXTINF:-1,夜色 - 小星", tracks[1]["audio_url"]])
        for period in ("month", "week"):
            self.now = api.period_bounds(period, self.now)[1]
            winners = self.request("GET", "/leaderboard?period=" + period)["last_winners"]
            self.assertEqual([first], [w["post_id"] for w in winners])

    def test_audio_cache_range_moderation_and_missing_tracks(self):
        raw = bytes(range(128))

        def resolve(title, artist):
            # A second writer must be able to acquire the DB during resolution.
            with self.app.transaction(True):
                pass
            if title == "清晨":
                return raw, "audio/mpeg", "test-library"
            return None

        resolver = Mock(side_effect=resolve)
        self.app = api.Community(track_resolver=None, clock=lambda: self.now, audio_resolver=resolver)
        self.server.community = self.app
        owner = self.register("音源作者")
        pid = self.post(owner, "清晨")["id"]
        topic = self.post(owner, "讨论话题", post_type="discussion")["id"]
        missing = self.post(owner, "无音源")["id"]
        path = f"/posts/{pid}?audio=1"
        self.request("GET", f"/posts/{topic}?audio=1", expected=404)
        resolver.assert_not_called()
        headers, body = self.get_media(path)
        self.assertEqual(body, raw)
        self.assertEqual(headers["Accept-Ranges"], "bytes")
        self.assertEqual(headers["X-Audio-Source"], "test-library")
        self.assertEqual(headers["Content-Type"], "audio/mpeg")
        self.assertEqual(headers["Cache-Control"], "public, max-age=1800")
        for part, start, end in (("0-15", 0, 15), ("120-", 120, 127), ("-4", 124, 127), ("80-999", 80, 127)):
            headers, body = self.get_media(path, 206, Range="bytes=" + part)
            self.assertEqual(headers["Content-Range"], f"bytes {start}-{end}/{len(raw)}")
            self.assertEqual(body, raw[start:end + 1])
        headers, _ = self.get_media(path, 416, Range="bytes=200-")
        self.assertEqual(headers["Content-Range"], "bytes */128")
        resolver.assert_called_once_with("清晨", "小星")
        for _ in range(2):
            err = self.request("GET", f"/posts/{missing}?audio=1", expected=404)
            self.assertEqual(err["error"], "暂未找到该曲在线音源")
        self.assertEqual(resolver.call_count, 2)
        self.now += 300
        self.request("GET", f"/posts/{missing}?audio=1", expected=404)
        self.assertEqual(resolver.call_count, 3)
        self.now += 21600
        self.get_media(path)
        self.assertEqual(resolver.call_count, 4)
        self.action("hide", post_id=pid, enabled=True)
        self.request("GET", path, expected=404)
        self.action("delete_post", post_id=pid)
        self.request("GET", path, expected=404)
        self.assertEqual(resolver.call_count, 4)

    def test_authorized_audio_local_file_and_revocation(self):
        pid = self.post(self.register("本地音源"))["id"]
        path = f"/posts/{pid}?audio=1"
        track = self.app.audio.library / f"p_{pid}.m4a"
        track.write_bytes(bytes(range(32)))
        headers, raw = self.get_media(path, 206, Range="bytes=0-15")
        self.assertEqual(headers["Content-Type"], "audio/mp4")
        self.assertEqual(headers["X-Audio-Source"], "local")
        self.assertEqual(raw, bytes(range(16)))
        track.unlink()
        self.request("GET", path, expected=404)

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
        api.Community(track_resolver=None, clock=lambda: self.now)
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

    def test_preview_audio_mime_normalization_and_matching(self):
        self.assertEqual(api._preview_normalize_audio_mime("audio/x-m4p", b""), "audio/mp4")
        self.assertEqual(api._preview_normalize_audio_mime("audio/x-m4a", b""), "audio/mp4")
        self.assertEqual(api._preview_normalize_audio_mime("application/octet-stream", b"\x00\x00\x00\x18ftypM4A "), "audio/mp4")
        self.assertEqual(api._preview_normalize_audio_mime("application/octet-stream", b"ID3\x04\x00"), "audio/mpeg")
        self.assertEqual(api._preview_normalize_audio_mime("text/html", b"<html>"), "")
        self.assertGreaterEqual(
            api._preview_match_score("SOLAR ECLIPSE", "Yuta Imai/Yvya", "SOLAR ECLIPSE", 'Yuta Imai Vs. BEMANI Sound Team "Yvya"'),
            9,
        )
        self.assertGreaterEqual(
            api._preview_match_score("Le Porteur d'Ombre (游戏《Orzmic》主线第七章最终曲)", "黒皇帝/AKA", "Le Porteur d'Ombre (feat. AKA)", "黒皇帝"),
            9,
        )
        self.assertGreaterEqual(
            api._preview_match_score("削いで、 (削去、　)", "r-906/初音ミク", "削いで、", "r-906"),
            9,
        )
        queries = api._preview_build_queries("削いで、 (削去、　)", "r-906/初音ミク")
        self.assertIn("削いで、 r-906", queries)


if __name__ == "__main__":
    unittest.main()
