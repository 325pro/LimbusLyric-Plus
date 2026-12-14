#!/usr/bin/env python3
"""Lightweight zero-dependency feedback collector + private admin board for LimbusLyric."""
import html
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

DATA_DIR = Path("/opt/1panel/www/sites/aiwuxian.cc/feedback_data")
DATA_DIR.mkdir(parents=True, exist_ok=True)
STORE_FILE = DATA_DIR / "feedback.jsonl"
TOKEN_FILE = DATA_DIR / "admin_token.txt"

if not TOKEN_FILE.exists():
    TOKEN_FILE.write_text(secrets.token_urlsafe(24) + "\n", encoding="utf-8")
    os.chmod(TOKEN_FILE, 0o600)
ADMIN_TOKEN = TOKEN_FILE.read_text(encoding="utf-8").strip()

LOCK = threading.Lock()
RATE_WINDOW = {}  # ip -> [timestamps]
TZ_CN = timezone(timedelta(hours=8))


def _client_ip(headers, fallback):
    xff = (headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    return (headers.get("CF-Connecting-IP") or xff or fallback or "unknown")[:64]


def _rate_ok(ip: str) -> bool:
    now = time.monotonic()
    with LOCK:
        hits = [t for t in RATE_WINDOW.get(ip, ()) if now - t < 3600]
        if len(hits) >= 8:
            RATE_WINDOW[ip] = hits
            return False
        hits.append(now)
        RATE_WINDOW[ip] = hits
        return True


def _load_rows():
    if not STORE_FILE.exists():
        return []
    rows = []
    for line in STORE_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            pass
    return rows


def _save_rows(rows):
    tmp = STORE_FILE.with_suffix(".jsonl.tmp")
    tmp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else ""), encoding="utf-8")
    os.replace(tmp, STORE_FILE)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, code, text):
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        parsed = urlsplit(self.path)
        if parsed.path == "/app/api/feedback":
            ip = _client_ip(self.headers, self.client_address[0])
            if not _rate_ok(ip):
                return self._json(429, {"ok": False, "error": "提交太频繁啦，请稍后再试。"})
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                return self._json(400, {"ok": False, "error": "无效请求"})
            if length <= 0 or length > 8192:
                return self._json(400, {"ok": False, "error": "反馈内容长度不合规"})
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                return self._json(400, {"ok": False, "error": "JSON 格式错误"})
            content = str(data.get("content") or "").strip()[:2000]
            if len(content) < 4:
                return self._json(400, {"ok": False, "error": "请至少填写 4 个字的描述"})
            with LOCK:
                rows = _load_rows()
                next_id = (max((int(r.get("id", 0)) for r in rows), default=0) + 1)
                entry = {
                    "id": next_id,
                    "time": datetime.now(TZ_CN).strftime("%Y-%m-%d %H:%M:%S"),
                    "platform": str(data.get("platform") or "")[:60],
                    "category": str(data.get("category") or "")[:40],
                    "version": str(data.get("version") or "")[:32],
                    "env": str(data.get("env") or "")[:80],
                    "content": content,
                    "contact": str(data.get("contact") or "")[:80],
                    "status": "open",
                    "ip": ip,
                }
                rows.append(entry)
                _save_rows(rows)
            return self._json(200, {"ok": True, "id": next_id})

        if parsed.path == "/app/api/feedback/action":
            qs = parse_qs(parsed.query)
            if (qs.get("token") or [""])[0] != ADMIN_TOKEN:
                return self._json(403, {"ok": False, "error": "forbidden"})
            length = int(self.headers.get("Content-Length") or "0")
            data = json.loads(self.rfile.read(min(length, 4096)).decode("utf-8"))
            fid = int(data.get("id") or 0)
            action = str(data.get("action") or "")
            with LOCK:
                rows = _load_rows()
                if action == "delete":
                    rows = [r for r in rows if int(r.get("id", 0)) != fid]
                elif action in ("done", "open"):
                    for r in rows:
                        if int(r.get("id", 0)) == fid:
                            r["status"] = action
                _save_rows(rows)
            return self._json(200, {"ok": True})

        return self._json(404, {"ok": False, "error": "not found"})

    def do_GET(self):
        parsed = urlsplit(self.path)
        qs = parse_qs(parsed.query)
        token = (qs.get("token") or [""])[0]
        if parsed.path == "/app/api/feedback/admin":
            if not secrets.compare_digest(token, ADMIN_TOKEN):
                return self._html(403, "<h3>403 Forbidden</h3>")
            with LOCK:
                rows = list(reversed(_load_rows()))
            cards = []
            for r in rows:
                st = r.get("status", "open")
                badge = '<span style="color:#8fe0b8">已处理</span>' if st == "done" else '<span style="color:#ffc486">待处理</span>'
                fid = int(r.get("id", 0))
                next_act = "open" if st == "done" else "done"
                next_lbl = "标为待处理" if st == "done" else "标为已处理"
                cards.append(
                    f'<div class="item {st}">'
                    f'<div class="top"><b>#{fid} · {html.escape(r.get("category",""))}</b> · {html.escape(r.get("platform",""))} {html.escape(r.get("version",""))} · {badge}'
                    f'<span class="time">{html.escape(r.get("time",""))}</span></div>'
                    f'<div class="meta">设备/播放器：{html.escape(r.get("env") or "未填")} ｜ 联系方式：{html.escape(r.get("contact") or "未填")}</div>'
                    f'<pre>{html.escape(r.get("content",""))}</pre>'
                    f'<div class="acts"><button onclick="act({fid},\'{next_act}\')">{next_lbl}</button>'
                    f'<button class="del" onclick="if(confirm(\'删除此条反馈？\'))act({fid},\'delete\')">删除</button></div>'
                    f'</div>'
                )
            body = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LimbusLyric 反馈管理看板</title>
<style>
body{{margin:0;padding:20px 16px 48px;background:#0f1015;color:#f2ece9;font-family:-apple-system,BlinkMacSystemFont,"Microsoft YaHei",sans-serif}}
.wrap{{max-width:760px;margin:0 auto}}
h1{{font-size:21px;margin:0 0 6px;color:#e3a7b3}}
.sub{{color:#a79fa4;font-size:13px;margin:0 0 16px}}
.item{{background:#1b1a23;border:1px solid rgba(238,229,226,.14);border-radius:16px;padding:14px 16px;margin-bottom:12px}}
.item.done{{opacity:.62}}
.top{{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:13.5px}}
.time{{margin-left:auto;color:#8e858b;font-size:12px}}
.meta{{color:#b6adb2;font-size:12.5px;margin:6px 0}}
pre{{white-space:pre-wrap;word-break:break-word;background:#111118;border-radius:10px;padding:10px 12px;margin:8px 0;font-family:inherit;font-size:14px;line-height:1.6}}
.acts{{display:flex;gap:8px}}
button{{border:1px solid rgba(227,167,179,.4);background:rgba(227,167,179,.15);color:#f2ece9;padding:6px 12px;border-radius:8px;cursor:pointer;font-size:12.5px}}
button.del{{border-color:rgba(248,113,113,.4);background:rgba(248,113,113,.12);color:#ffc7c7}}
</style></head><body><div class="wrap">
<h1>🐛 LimbusLyric 用户反馈看板（共 {len(rows)} 条）</h1>
<p class="sub">此链接含私密访问凭证，请仅本人收藏保存。</p>
{''.join(cards) if cards else '<div class="item">目前还没有收到用户反馈～</div>'}
</div><script>
function act(id, action){{
  fetch('/app/api/feedback/action?token={ADMIN_TOKEN}',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{id:id,action:action}})}})
    .then(function(){{location.reload();}});
}}
</script></body></html>"""
            return self._html(200, body)

        return self._json(404, {"ok": False, "error": "not found"})


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", 18910), Handler)
    srv.serve_forever()
