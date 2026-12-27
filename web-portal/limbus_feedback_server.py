#!/usr/bin/env python3
"""Lightweight zero-dependency feedback collector + visual admin dashboard + live download stats for LimbusLyric."""
import base64
import hashlib
import html
import json
import os
import re
import secrets
import tempfile
import threading
import time
import urllib.request
import zlib
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

DATA_DIR = Path("/opt/1panel/www/sites/aiwuxian.cc/feedback_data")
DATA_DIR.mkdir(parents=True, exist_ok=True)
STORE_FILE = DATA_DIR / "feedback.jsonl"
LOGS_DIR = DATA_DIR / "logs"
STATS_FILE = DATA_DIR / "download_stats.json"
TOKEN_FILE = DATA_DIR / "admin_token.txt"
ACCESS_LOG = Path("/opt/1panel/www/sites/aiwuxian.cc/log/access.log")
GITHUB_RELEASES_API = "https://api.github.com/repos/325pro/LimbusLyric-Plus/releases"
DL_LOG_RE = re.compile(
    r'^\s*(?P<ip>\S+)\s+[^"]*?(?:\[(?P<stamp>[^\]"]*)\]\s+)?'
    r'"GET\s+(?P<path>/app/[^\s?"]+\.(?P<ext>apk|exe|zip|appimage|tar\.gz|tgz|deb|rpm))(?=[?\s"])[^"]*"\s+'
    r'(?P<status>200|206)\s+(?P<size>\d+)(?=\s|$)', re.IGNORECASE)
DL_DEDUP_SECONDS = 1800
DL_RETENTION_SECONDS = 7200

# Storage & anti-flood hard caps (prevents disk or memory exhaustion)
MAX_FEEDBACK_ITEMS = 500
MAX_FEEDBACK_BODY_BYTES = 256 * 1024
MAX_LOG_B64 = 200 * 1024
MAX_LOG_BYTES = 512 * 1024
MAX_LOGS_TOTAL_BYTES = 50 * 1024 * 1024
MAX_STORE_BYTES = 2 * 1024 * 1024  # 2 MB hard cap
RATE_LIMIT_PER_HOUR = 6
DUP_WINDOW_SECONDS = 600

if not TOKEN_FILE.exists():
    TOKEN_FILE.write_text(secrets.token_urlsafe(24) + "\n", encoding="utf-8")
    os.chmod(TOKEN_FILE, 0o600)
ADMIN_TOKEN = TOKEN_FILE.read_text(encoding="utf-8").strip()

LOCK = threading.Lock()
RATE_WINDOW = {}   # ip -> [timestamps]
RECENT_DUP = {}    # (ip, sha1) -> timestamp
TZ_CN = timezone(timedelta(hours=8))
STATS_CACHE = {"at": 0.0, "payload": None}
# Only scheduling is process-local. Download counts always come from download_stats.json.
GH_CACHE = {"next_at": 0.0, "refreshing": False}
_STATS_COUNTERS = ("log_inode", "log_offset", "site_android", "site_pc", "site_linux",
                   "gh_archived_android", "gh_archived_pc", "gh_archived_linux",
                   "max_android", "max_pc", "max_linux")


def _client_ip(headers, fallback):
    xff = (headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    return (headers.get("CF-Connecting-IP") or xff or fallback or "unknown")[:64]


def _rate_and_dup_check(ip: str, content: str):
    now = time.monotonic()
    digest = hashlib.sha1(content.strip().lower().encode("utf-8", errors="ignore")).hexdigest()[:16]
    with LOCK:
        # Clean expired duplicate cache periodically
        if len(RECENT_DUP) > 1000:
            for k, ts in list(RECENT_DUP.items()):
                if now - ts > DUP_WINDOW_SECONDS:
                    RECENT_DUP.pop(k, None)
        last_dup = RECENT_DUP.get((ip, digest))
        if last_dup is not None and now - last_dup < DUP_WINDOW_SECONDS:
            return False, "相同内容刚才已经提交过啦，请勿重复提交。"
        hits = [t for t in RATE_WINDOW.get(ip, ()) if now - t < 3600]
        if len(hits) >= RATE_LIMIT_PER_HOUR:
            RATE_WINDOW[ip] = hits
            return False, "提交太频繁啦，每小时最多提交 6 条，请稍后再试。"
        hits.append(now)
        RATE_WINDOW[ip] = hits
        RECENT_DUP[(ip, digest)] = now
        return True, ""


def _load_stats():
    try:
        st = json.loads(STATS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        st = {}
    # Never overwrite an unreadable ledger with zeroes.
    if not isinstance(st, dict) or not isinstance(st.get("gh_assets", {}), dict):
        raise ValueError("Invalid download statistics")
    for key in _STATS_COUNTERS:
        st[key] = max(0, int(st.get(key, 0)))
    st.setdefault("gh_assets", {})
    if not isinstance(st.get("recent_dl"), dict):
        st["recent_dl"] = {}
    return st


def _save_stats(st):
    tmp = STATS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATS_FILE)


def _classify_download_platform(name_or_path: str):
    name = name_or_path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name.endswith(".apk"):
        return "android"
    if name.endswith((".appimage", ".tar.gz", ".tgz", ".deb", ".rpm")) or (
            name.endswith(".zip") and "linux" in name):
        return "linux"
    if name.endswith((".exe", ".zip")):
        return "pc"
    return None


def _refresh_site_downloads(st):
    """Advance the log cursor in the same snapshot as the GitHub counters."""
    recent = st.setdefault("recent_dl", {})
    advanced = False
    if ACCESS_LOG.is_file():
        try:
            stat = ACCESS_LOG.stat()
            inode, size = int(stat.st_ino), int(stat.st_size)
            offset = st["log_offset"]
            if inode != st["log_inode"] or size < offset:
                offset = 0
            if size > offset:
                with ACCESS_LOG.open("rb") as f:
                    f.seek(offset)
                    chunk = f.read()
                    new_offset = f.tell()
                for line in chunk.decode("utf-8", errors="ignore").splitlines():
                    if "WuxianReleaseSync/" in line:
                        continue
                    m = DL_LOG_RE.search(line)
                    if not m or int(m["size"]) < 1_000_000:
                        continue
                    platform = _classify_download_platform(m["path"])
                    if platform is None:
                        continue
                    try:
                        ts = datetime.strptime(m["stamp"] or "", "%d/%b/%Y:%H:%M:%S %z").timestamp()
                    except (ValueError, OverflowError, OSError):
                        ts = time.time()
                    key = f'{m["ip"]}|{m["path"]}'
                    last = recent.get(key)
                    # Each qualifying fragment extends the same download session.
                    if isinstance(last, (int, float)) and abs(ts - last) <= DL_DEDUP_SECONDS:
                        recent[key] = max(last, ts)
                        continue
                    recent[key] = ts
                    st["site_" + platform] += 1
                st["log_inode"] = inode
                st["log_offset"] = new_offset
                advanced = True
        except OSError:
            pass
    # Prune after replay so historical fragments in the same batch still coalesce.
    now = time.time()
    st["recent_dl"] = {key: ts for key, ts in recent.items()
                       if isinstance(ts, (int, float)) and 0 <= now - ts <= DL_RETENTION_SECONDS}
    return advanced or len(st["recent_dl"]) != len(recent)


def _refresh_github_downloads():
    """Fetch observations without LOCK. An empty successful response retires no assets."""
    req = urllib.request.Request(
        GITHUB_RELEASES_API,
        headers={"User-Agent": "LimbusLyric-Stats/1.0", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=4) as resp:
        releases = json.loads(resp.read())
    if not isinstance(releases, list):
        raise ValueError("Invalid GitHub releases response")
    observations = {}
    for release in releases:
        for asset in release.get("assets") or []:
            name = str(asset.get("name") or "")
            platform = _classify_download_platform(name)
            if platform is None or asset.get("id") is None:
                continue
            key = str(asset["id"])
            if not key.isdecimal():
                continue
            count = max(0, int(asset.get("download_count") or 0))
            if key not in observations or count > observations[key]["count"]:
                observations[key] = {"platform": platform, "count": count}
    return observations


def _merge_download_stats(observations):
    """Called under LOCK after network I/O. Publish only after an atomic commit."""
    st = _load_stats()
    dirty = _refresh_site_downloads(st)
    assets = st["gh_assets"]
    for key, item in observations.items():
        # A replacement has a new ID. Keep the old one, even when absent from GitHub.
        if key not in assets:
            assets[key] = item
            dirty = True
            continue
        stored = assets[key]
        if stored["platform"] == "pc" and item["platform"] == "linux":
            # Older ledgers counted Linux ZIPs as Windows. Move their previous
            # counts out of the Windows high-water mark exactly once.
            st["max_pc"] = max(0, st["max_pc"] - stored["count"])
            stored["platform"] = "linux"
            dirty = True
        if item["count"] > stored["count"]:
            stored["count"] = item["count"]
            dirty = True

    ga = st["gh_archived_android"]
    gp = st["gh_archived_pc"]
    gl = st["gh_archived_linux"]
    for item in assets.values():
        if item["platform"] == "android":
            ga += item["count"]
        elif item["platform"] == "pc":
            gp += item["count"]
        elif item["platform"] == "linux":
            gl += item["count"]

    android_total = max(st["max_android"], st["site_android"] + ga)
    pc_total = max(st["max_pc"], st["site_pc"] + gp)
    linux_total = max(st["max_linux"], st["site_linux"] + gl)
    if (dirty or android_total != st["max_android"] or pc_total != st["max_pc"]
            or linux_total != st["max_linux"]):
        st["max_android"] = android_total
        st["max_pc"] = pc_total
        st["max_linux"] = linux_total
        _save_stats(st)
    return {
        "ok": True,
        "total": android_total + pc_total + linux_total,
        "android": android_total,
        "pc": pc_total,
        "linux": linux_total,
        "site_total": st["site_android"] + st["site_pc"] + st["site_linux"],
        "github_total": ga + gp + gl,
    }


def _get_download_stats():
    with LOCK:
        now = time.monotonic()
        refresh = not GH_CACHE["refreshing"] and now >= GH_CACHE["next_at"]
        if not refresh and STATS_CACHE["payload"] is not None and now - STATS_CACHE["at"] < 15:
            return STATS_CACHE["payload"]
        if refresh:
            GH_CACHE["refreshing"] = True

    # Concurrent callers can still read the persisted counters while GitHub is slow.
    observations = {}
    retry_after = 60
    if refresh:
        try:
            observations = _refresh_github_downloads()
            retry_after = 600
        except Exception:
            pass

    with LOCK:
        try:
            payload = _merge_download_stats(observations)
            STATS_CACHE.update(at=time.monotonic(), payload=payload)
            return payload
        except (OSError, ValueError, TypeError, KeyError):
            retry_after = 60
            return STATS_CACHE["payload"] or {"ok": False, "error": "下载统计暂时不可用"}
        finally:
            if refresh:
                GH_CACHE.update(next_at=time.monotonic() + retry_after, refreshing=False)


def _load_rows():
    if not STORE_FILE.exists():
        return []
    rows = []
    for line in STORE_FILE.read_text(encoding="utf-8", errors="ignore").split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            pass
    return rows


def _unpack_log(packed):
    # Accept one complete gzip member, including its checksum, with a hard
    # output bound. Never flush unconsumed input into an unbounded buffer.
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    raw = inflater.decompress(packed, MAX_LOG_BYTES + 1)
    if not raw or len(raw) > MAX_LOG_BYTES or not inflater.eof or inflater.unused_data:
        raise ValueError("invalid or oversized gzip")
    raw.decode("utf-8")
    return raw


def _parse_log(data):
    summary = data.get("log_summary", "")
    if not isinstance(summary, str):
        raise ValueError("invalid log summary")
    if "log_gzip_b64" not in data:
        return None
    encoded = data["log_gzip_b64"]
    if not isinstance(encoded, str) or not 0 < len(encoded) <= MAX_LOG_B64:
        raise ValueError("invalid log attachment")
    packed = base64.b64decode(encoded, validate=True)
    raw = _unpack_log(packed)
    summary = summary[:160]
    summary.encode("utf-8")
    return packed, len(raw), summary


def _write_log(name, packed):
    LOGS_DIR.mkdir(mode=0o700, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=LOGS_DIR, suffix=".tmp", delete=False)
    temp_path = Path(tmp.name)
    try:
        with tmp:
            tmp.write(packed)
        os.replace(temp_path, LOGS_DIR / name)
    finally:
        temp_path.unlink(missing_ok=True)


def _log_sizes():
    sizes = {}
    for path in LOGS_DIR.glob("fb_*.log.gz"):
        if re.fullmatch(r"fb_[0-9]+\.log\.gz", path.name) and not path.is_symlink() and path.is_file():
            try:
                sizes[path.name] = path.stat().st_size
            except FileNotFoundError:
                continue
    return sizes


def _remove_log(name):
    try:
        (LOGS_DIR / name).unlink(missing_ok=True)
    except OSError:
        # A later save retries orphan cleanup.
        pass


def _save_rows(rows):
    # All writers hold LOCK. Commit metadata before removing old files, so a
    # failed write never destroys attachments referenced by the previous JSONL.
    sizes = _log_sizes()
    retained = {}
    for row in rows:
        name = f"fb_{row.get('id')}.log.gz"
        if row.get("log_file") == name and name in sizes:
            retained[name] = row
    total = sum(sizes[name] for name in retained)
    if total > MAX_LOGS_TOTAL_BYTES:
        oldest = sorted(retained, key=lambda n: (retained[n].get("status") != "done", int(retained[n]["id"])))
        for name in oldest:
            del retained[name]
            total -= sizes[name]
            if total <= MAX_LOGS_TOTAL_BYTES:
                break
    for row in rows:
        if row.get("log_file") and retained.get(row["log_file"]) is not row:
            for key in ("log_file", "log_bytes", "log_gz_bytes", "log_summary"):
                row.pop(key, None)
    tmp = STORE_FILE.with_suffix(".jsonl.tmp")
    tmp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else ""), encoding="utf-8")
    os.replace(tmp, STORE_FILE)
    for name in sizes.keys() - retained.keys():
        _remove_log(name)


def _store_bytes():
    try:
        return STORE_FILE.stat().st_size if STORE_FILE.exists() else 0
    except Exception:
        return 0


def _render_admin_html(rows, token):
    total = len(rows)
    open_cnt = sum(1 for r in rows if r.get("status", "open") != "done")
    done_cnt = total - open_cnt
    used_bytes = _store_bytes()
    used_kb = used_bytes / 1024.0
    logs_kb = sum(_log_sizes().values()) / 1024.0
    cap_pct = min(100, int(round((total / MAX_FEEDBACK_ITEMS) * 100))) if MAX_FEEDBACK_ITEMS else 0
    rows_json = json.dumps(rows, ensure_ascii=False).replace("</", "<\\/")
    tok_js = json.dumps(token)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LimbusLyric 反馈可视化管理后台</title>
<style>
  :root {{
    --bg:#0b0a10; --card:rgba(27,25,36,.92); --soft:rgba(39,36,52,.85);
    --border:rgba(238,229,226,.13); --ivory:#f2ece9; --mist:#b6adb2;
    --rose:#e3a7b3; --mint:#8fe0b8; --amber:#ffc486; --danger:#f87171;
  }}
  * {{ box-sizing:border-box; }}
  body {{
    margin:0; padding:24px 18px 64px;
    background:radial-gradient(circle at 18% 0%, #311d2a 0%, var(--bg) 48%);
    color:var(--ivory);
    font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
    line-height:1.6; min-height:100vh;
  }}
  .wrap {{ max-width:1080px; margin:0 auto; }}
  .head {{ display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:12px; margin-bottom:18px; }}
  h1 {{ margin:0; font-size:23px; color:var(--ivory); }}
  .sub {{ margin:4px 0 0; color:var(--mist); font-size:13px; }}
  .head-acts {{ display:flex; gap:8px; flex-wrap:wrap; }}
  .stats {{ display:grid; grid-template-columns:repeat(4,1fr); gap:12px; margin-bottom:16px; }}
  @media (max-width:760px) {{ .stats {{ grid-template-columns:repeat(2,1fr); }} }}
  .stat {{
    background:var(--card); border:1px solid var(--border); border-radius:16px; padding:14px 16px;
  }}
  .stat .k {{ font-size:12px; color:var(--mist); }}
  .stat .v {{ font-size:24px; font-weight:800; margin-top:2px; }}
  .stat.open .v {{ color:var(--amber); }}
  .stat.done .v {{ color:var(--mint); }}
  .stat.cap .v {{ color:var(--rose); font-size:18px; margin-top:6px; }}
  .bar {{ height:6px; border-radius:999px; background:rgba(255,255,255,.08); margin-top:8px; overflow:hidden; }}
  .bar > i {{ display:block; height:100%; background:linear-gradient(90deg,var(--mint),var(--rose)); width:{cap_pct}%; }}
  .toolbar {{
    display:flex; flex-wrap:wrap; gap:10px; align-items:center; justify-content:space-between;
    background:var(--card); border:1px solid var(--border); border-radius:16px; padding:12px 14px; margin-bottom:14px;
  }}
  .filters {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; flex:1; }}
  input[type=search], select {{
    background:#121119; color:var(--ivory); border:1px solid var(--border); border-radius:10px;
    padding:8px 11px; font-size:13.5px; outline:none;
  }}
  input[type=search] {{ min-width:210px; flex:1; max-width:320px; }}
  input[type=search]:focus, select:focus {{ border-color:var(--rose); }}
  .bulk {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; }}
  button, a.btn {{
    display:inline-flex; align-items:center; gap:5px; text-decoration:none;
    border:1px solid rgba(227,167,179,.36); background:rgba(227,167,179,.13);
    color:var(--ivory); padding:7px 12px; border-radius:10px; cursor:pointer;
    font-size:13px; font-weight:600; transition:all .15s;
  }}
  button:hover, a.btn:hover {{ background:rgba(227,167,179,.24); }}
  button.mint {{ border-color:rgba(143,224,184,.4); background:rgba(143,224,184,.14); color:#d8fae8; }}
  button.warn {{ border-color:rgba(255,196,134,.42); background:rgba(255,196,134,.14); color:#ffe4c4; }}
  button.del {{ border-color:rgba(248,113,113,.45); background:rgba(248,113,113,.13); color:#ffd0d0; }}
  button.del:hover {{ background:rgba(248,113,113,.26); }}
  button:disabled {{ opacity:.42; cursor:not-allowed; }}
  .list {{ display:flex; flex-direction:column; gap:12px; }}
  .item {{
    background:var(--card); border:1px solid var(--border); border-radius:18px; padding:16px 18px;
    transition:border-color .15s;
  }}
  .item:hover {{ border-color:rgba(227,167,179,.34); }}
  .item.done {{ opacity:.66; }}
  .item-top {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; font-size:13.5px; }}
  .chk {{ width:17px; height:17px; accent-color:var(--rose); cursor:pointer; }}
  .pill {{
    display:inline-block; padding:2px 9px; border-radius:999px; font-size:11.5px; font-weight:700;
    background:rgba(255,255,255,.08); border:1px solid var(--border); color:var(--ivory);
  }}
  .pill.open {{ background:rgba(255,196,134,.15); border-color:rgba(255,196,134,.4); color:var(--amber); }}
  .pill.done {{ background:rgba(143,224,184,.15); border-color:rgba(143,224,184,.4); color:var(--mint); }}
  .time {{ margin-left:auto; color:#968c94; font-size:12px; }}
  .meta {{ color:var(--mist); font-size:12.5px; margin:7px 0; display:flex; flex-wrap:wrap; gap:14px; }}
  pre {{
    white-space:pre-wrap; word-break:break-word; background:#12111a; border:1px solid rgba(255,255,255,.07);
    border-radius:12px; padding:12px 14px; margin:8px 0 10px; font-family:inherit; font-size:14px; line-height:1.65;
  }}
  .acts {{ display:flex; flex-wrap:wrap; gap:8px; }}
  .empty {{
    text-align:center; padding:48px 20px; background:var(--card); border:1px dashed var(--border);
    border-radius:18px; color:var(--mist);
  }}
  .toast {{
    position:fixed; bottom:24px; right:24px; padding:10px 16px; border-radius:12px;
    background:#1f1d2b; border:1px solid rgba(143,224,184,.5); color:#d8fae8;
    font-size:13.5px; font-weight:600; box-shadow:0 10px 28px rgba(0,0,0,.45);
    opacity:0; pointer-events:none; transition:opacity .2s;
  }}
  .toast.show {{ opacity:1; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="head">
    <div>
      <h1>🛠️ LimbusLyric 用户反馈可视化后台</h1>
      <p class="sub">仅限本人通过私密凭证访问 · 支持筛选阅读、已处理归档、单条/批量清理与防爆仓配额监控</p>
    </div>
    <div class="head-acts">
      <a class="btn" href="/app/" target="_blank">🌐 打开官网首页</a>
      <a class="btn" href="/app/api/feedback/export?token={html.escape(token)}">💾 导出 JSON 备份</a>
      <button type="button" onclick="location.reload()">🔄 刷新</button>
    </div>
  </div>

  <div class="stats">
    <div class="stat"><div class="k">反馈总数</div><div class="v" id="sTotal">{total}</div></div>
    <div class="stat open"><div class="k">待处理</div><div class="v" id="sOpen">{open_cnt}</div></div>
    <div class="stat done"><div class="k">已处理</div><div class="v" id="sDone">{done_cnt}</div></div>
    <div class="stat cap">
      <div class="k">防爆仓配额（上限 {MAX_FEEDBACK_ITEMS} 条 / 2 MB）</div>
      <div class="v">{total} / {MAX_FEEDBACK_ITEMS} · {used_kb:.1f} KB</div>
      <div class="k">日志附件 {logs_kb:.1f} KB / {MAX_LOGS_TOTAL_BYTES // (1024 * 1024)} MB</div>
      <div class="bar"><i></i></div>
    </div>
  </div>

  <div class="toolbar">
    <div class="filters">
      <input type="search" id="q" placeholder="搜索内容 / 平台 / 版本 / 联系方式..." oninput="render()">
      <select id="fStatus" onchange="render()">
        <option value="all">全部状态</option>
        <option value="open">仅看「待处理」</option>
        <option value="done">仅看「已处理」</option>
      </select>
      <select id="fPlatform" onchange="render()">
        <option value="all">全部平台</option>
        <option value="Android">Android 手机版</option>
        <option value="Windows">Windows 电脑版</option>
        <option value="Linux">Linux 电脑版</option>
      </select>
    </div>
    <div class="bulk">
      <button type="button" onclick="toggleSelectAll()">☑️ 全选当前</button>
      <button type="button" class="del" id="btnDelSel" onclick="deleteSelected()" disabled>🗑️ 删除所选 (<span id="selCnt">0</span>)</button>
      <button type="button" class="warn" onclick="clearDone()">🧹 清空已处理 ({done_cnt})</button>
      <button type="button" class="del" onclick="clearAll()">⚠️ 清空全部</button>
    </div>
  </div>

  <div id="list" class="list"></div>
</div>
<div id="toast" class="toast"></div>

<script>
var TOKEN = {tok_js};
var ROWS = {rows_json};
var SELECTED = new Set();

function esc(s) {{
  return String(s || "").replace(/[&<>"']/g, function(c) {{
    return ({{"&":"&amp;","<":"&lt;",">":"&gt;","\\"":"&quot;","'":"&#39;"}})[c];
  }});
}}
function showToast(msg) {{
  var el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  setTimeout(function() {{ el.classList.remove("show"); }}, 1800);
}}
function filtered() {{
  var q = (document.getElementById("q").value || "").trim().toLowerCase();
  var st = document.getElementById("fStatus").value;
  var pf = document.getElementById("fPlatform").value;
  return ROWS.filter(function(r) {{
    var rSt = r.status === "done" ? "done" : "open";
    if (st !== "all" && rSt !== st) return false;
    if (pf !== "all" && String(r.platform || "").indexOf(pf) === -1) return false;
    if (q) {{
      var hay = [r.id, r.platform, r.category, r.version, r.env, r.content, r.contact, r.time].join(" ").toLowerCase();
      if (hay.indexOf(q) === -1) return false;
    }}
    return true;
  }});
}}
function updateSelUI() {{
  document.getElementById("selCnt").textContent = SELECTED.size;
  document.getElementById("btnDelSel").disabled = SELECTED.size === 0;
}}
function toggleId(id, checked) {{
  if (checked) SELECTED.add(id); else SELECTED.delete(id);
  updateSelUI();
}}
function toggleSelectAll() {{
  var list = filtered();
  var allIn = list.length > 0 && list.every(function(r) {{ return SELECTED.has(r.id); }});
  if (allIn) {{ list.forEach(function(r) {{ SELECTED.delete(r.id); }}); }}
  else {{ list.forEach(function(r) {{ SELECTED.add(r.id); }}); }}
  render();
}}
function postAction(payload) {{
  return fetch("/app/api/feedback/action?token=" + encodeURIComponent(TOKEN), {{
    method: "POST",
    headers: {{ "Content-Type": "application/json" }},
    body: JSON.stringify(payload)
  }}).then(function(r) {{ return r.json(); }});
}}
function act(id, action) {{
  if (action === "delete" && !confirm("确认永久删除反馈 #" + id + "？")) return;
  postAction({{ id: id, action: action }}).then(function(d) {{
    if (d && d.ok) location.reload();
  }});
}}
function deleteSelected() {{
  var ids = Array.from(SELECTED);
  if (!ids.length) return;
  if (!confirm("确认批量删除选中的 " + ids.length + " 条反馈？删除后不可恢复。")) return;
  postAction({{ action: "bulk_delete", ids: ids }}).then(function(d) {{
    if (d && d.ok) location.reload();
  }});
}}
function clearDone() {{
  if (!confirm("确认一键清空所有「已处理」的反馈记录以释放空间？")) return;
  postAction({{ action: "clear_done" }}).then(function(d) {{
    if (d && d.ok) location.reload();
  }});
}}
function clearAll() {{
  if (!confirm("危险操作：确认清空全部反馈记录？（建议先点右上角导出 JSON 备份）")) return;
  if (!confirm("请再次确认：真的要清空全部反馈吗？")) return;
  postAction({{ action: "clear_all" }}).then(function(d) {{
    if (d && d.ok) location.reload();
  }});
}}
function copyText(id) {{
  var r = ROWS.find(function(x) {{ return x.id === id; }});
  if (!r) return;
  var txt = "[#" + r.id + "] " + (r.category || "") + " | " + (r.platform || "") + " " + (r.version || "")
    + "\\n环境：" + (r.env || "未填") + " | 联系：" + (r.contact || "未填") + "\\n内容：" + (r.content || "");
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(txt).then(function() {{ showToast("已复制反馈 #" + id); }});
  }}
}}
function render() {{
  var items = filtered();
  var box = document.getElementById("list");
  if (!items.length) {{
    box.innerHTML = '<div class="empty">当前筛选条件下暂无用户反馈，服务器存储非常清爽～</div>';
    updateSelUI();
    return;
  }}
  box.innerHTML = items.map(function(r) {{
    var isDone = r.status === "done";
    var checked = SELECTED.has(r.id) ? "checked" : "";
    var logUrl = '/app/api/feedback/log?id=' + encodeURIComponent(r.id) + '&token=' + encodeURIComponent(TOKEN);
    return '<div class="item ' + (isDone ? 'done' : '') + '">'
      + '<div class="item-top">'
      + '<input class="chk" type="checkbox" ' + checked + ' onchange="toggleId(' + r.id + ', this.checked)">'
      + '<strong>#' + r.id + '</strong>'
      + '<span class="pill ' + (isDone ? 'done' : 'open') + '">' + (isDone ? '已处理' : '待处理') + '</span>'
      + '<span class="pill">' + esc(r.category || '反馈') + '</span>'
      + '<span class="pill">' + esc(r.platform || '未选平台') + (r.version ? ' · ' + esc(r.version) : '') + '</span>'
      + '<span class="time">' + esc(r.time || '') + '</span>'
      + '</div>'
      + '<div class="meta">'
      + '<span>📱 环境：' + esc(r.env || '未填写') + '</span>'
      + '<span>📮 联系：' + esc(r.contact || '未填写') + '</span>'
      + '<span>🌐 来源 IP：' + esc(r.ip || '-') + '</span>'
      + (r.log_file ? '<span class="pill">📄 日志 ' + (r.log_gz_bytes / 1024).toFixed(1) + ' KB · ' + esc(r.log_summary || '') + '</span>' : '')
      + '</div>'
      + '<pre>' + esc(r.content || '') + '</pre>'
      + '<div class="acts">'
      + (r.log_file ? '<a class="btn" target="_blank" rel="noopener noreferrer" href="' + logUrl + '">📄 查看日志</a>'
        + '<a class="btn" referrerpolicy="no-referrer" href="' + logUrl + '&download=1">⬇️ 下载日志</a>' : '')
      + '<button class="mint" onclick="act(' + r.id + ', \\'' + (isDone ? 'open' : 'done') + '\\')">' + (isDone ? '↩️ 标为待处理' : '✅ 标为已处理') + '</button>'
      + '<button onclick="copyText(' + r.id + ')">📋 复制文本</button>'
      + '<button class="del" onclick="act(' + r.id + ', \\'delete\\')">🗑️ 删除</button>'
      + '</div></div>';
  }}).join("");
  updateSelUI();
}}
render();
</script>
</body>
</html>"""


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
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                return self._json(400, {"ok": False, "error": "无效请求"})
            if length <= 0 or length > MAX_FEEDBACK_BODY_BYTES:
                return self._json(400, {"ok": False, "error": "反馈内容长度不合规"})
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                return self._json(400, {"ok": False, "error": "JSON 格式错误"})
            if not isinstance(data, dict):
                return self._json(400, {"ok": False, "error": "反馈格式错误"})
            if "log_gzip_b64" not in data and length > 8192:
                return self._json(400, {"ok": False, "error": "反馈内容长度不合规"})
            try:
                attachment = _parse_log(data)
            except (ValueError, zlib.error):
                return self._json(400, {"ok": False, "error": "日志格式错误或超过大小限制，请重新扫描或取消附带日志。"})
            content = str(data.get("content") or "").strip()[:2000]
            if len(content) < 4:
                return self._json(400, {"ok": False, "error": "请至少填写 4 个字的描述"})

            ok_rate, err_msg = _rate_and_dup_check(ip, content)
            if not ok_rate:
                return self._json(429, {"ok": False, "error": err_msg})

            with LOCK:
                rows = _load_rows()
                next_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
                if len(rows) >= MAX_FEEDBACK_ITEMS or _store_bytes() >= MAX_STORE_BYTES:
                    # Auto-prune oldest 'done' items first to keep service healthy without losing open bugs
                    pruned = False
                    for idx, r in enumerate(rows):
                        if r.get("status") == "done":
                            rows.pop(idx)
                            pruned = True
                            break
                    if not pruned:
                        return self._json(503, {"ok": False, "error": "当前站内反馈箱已满，请稍后再试或使用 GitHub Issues 提交。"})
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
                try:
                    if attachment:
                        packed, raw_size, summary = attachment
                        name = f"fb_{next_id}.log.gz"
                        _write_log(name, packed)
                        entry.update(log_file=name, log_bytes=raw_size, log_gz_bytes=len(packed), log_summary=summary)
                    rows.append(entry)
                    _save_rows(rows)
                except (OSError, UnicodeError):
                    if "log_file" in entry:
                        _remove_log(entry["log_file"])
                    return self._json(503, {"ok": False, "error": "暂时无法保存反馈，请稍后再试。"})
            return self._json(200, {"ok": True, "id": next_id})

        if parsed.path == "/app/api/feedback/action":
            qs = parse_qs(parsed.query)
            if not secrets.compare_digest((qs.get("token") or [""])[0], ADMIN_TOKEN):
                return self._json(403, {"ok": False, "error": "forbidden"})
            length = int(self.headers.get("Content-Length") or "0")
            try:
                data = json.loads(self.rfile.read(min(length, 32768)).decode("utf-8"))
            except Exception:
                return self._json(400, {"ok": False, "error": "invalid json"})
            action = str(data.get("action") or "")
            with LOCK:
                rows = _load_rows()
                if action == "delete":
                    fid = int(data.get("id") or 0)
                    rows = [r for r in rows if int(r.get("id", 0)) != fid]
                elif action == "bulk_delete":
                    ids = {int(x) for x in (data.get("ids") or []) if str(x).isdigit()}
                    rows = [r for r in rows if int(r.get("id", 0)) not in ids]
                elif action == "clear_done":
                    rows = [r for r in rows if r.get("status") != "done"]
                elif action == "clear_all":
                    rows = []
                elif action in ("done", "open"):
                    fid = int(data.get("id") or 0)
                    for r in rows:
                        if int(r.get("id", 0)) == fid:
                            r["status"] = action
                else:
                    return self._json(400, {"ok": False, "error": "unknown action"})
                _save_rows(rows)
            return self._json(200, {"ok": True, "remaining": len(rows)})

        return self._json(404, {"ok": False, "error": "not found"})

    def _serve_log(self, qs, token):
        if not token or not token.isascii() or not secrets.compare_digest(token, ADMIN_TOKEN):
            return self._json(403, {"ok": False, "error": "forbidden"})
        fid = (qs.get("id") or [""])[0]
        if not re.fullmatch(r"[1-9][0-9]{0,18}", fid):
            return self._json(400, {"ok": False, "error": "无效反馈编号"})
        name = f"fb_{fid}.log.gz"
        path = LOGS_DIR / name
        try:
            with LOCK:
                exists = any(r.get("id") == int(fid) and r.get("log_file") == name for r in _load_rows())
                if not exists or path.is_symlink() or not path.is_file():
                    return self._json(404, {"ok": False, "error": "未找到日志"})
                with path.open("rb") as stream:
                    packed = stream.read(MAX_LOG_B64 * 3 // 4 + 1)
            if len(packed) > MAX_LOG_B64 * 3 // 4:
                raise ValueError("oversized attachment")
            body = _unpack_log(packed)
        except (OSError, ValueError, zlib.error):
            return self._json(500, {"ok": False, "error": "日志暂时无法读取"})
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        if qs.get("download") == ["1"]:
            self.send_header("Content-Disposition", f'attachment; filename="LimbusLyric_feedback_{fid}.log"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path == "/app/api/stats":
            return self._json(200, _get_download_stats())
        qs = parse_qs(parsed.query)
        token = (qs.get("token") or [""])[0]
        if parsed.path == "/app/api/feedback/log":
            return self._serve_log(qs, token)
        if parsed.path == "/app/api/feedback/admin":
            if not secrets.compare_digest(token, ADMIN_TOKEN):
                return self._html(403, "<h3>403 Forbidden</h3>")
            with LOCK:
                rows = list(reversed(_load_rows()))
            return self._html(200, _render_admin_html(rows, ADMIN_TOKEN))
        if parsed.path == "/app/api/feedback/export":
            if not secrets.compare_digest(token, ADMIN_TOKEN):
                return self._json(403, {"ok": False, "error": "forbidden"})
            with LOCK:
                rows = _load_rows()
            body = json.dumps(rows, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="limbus_feedback_backup.json"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        return self._json(404, {"ok": False, "error": "not found"})


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", 18910), Handler)
    srv.serve_forever()
