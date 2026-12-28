#!/usr/bin/env python3
"""Lightweight zero-dependency feedback collector + visual admin dashboard + live download stats for LimbusLyric."""
import argparse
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
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

DATA_DIR = Path("/opt/1panel/www/sites/aiwuxian.cc/feedback_data")
STORE_FILE = DATA_DIR / "feedback.jsonl"
LOGS_DIR = DATA_DIR / "logs"
STATS_FILE = DATA_DIR / "download_stats.json"
TOKEN_FILE = DATA_DIR / "admin_token.txt"
ACCESS_LOG = Path("/opt/1panel/www/sites/aiwuxian.cc/log/access.log")
GITHUB_RELEASES_API = "https://api.github.com/repos/325pro/WuxianLyric/releases?per_page=100"
PLATFORMS = ("android", "pc", "linux")
DL_ROOTS = (Path("/opt/1panel/www/sites/aiwuxian.cc/app"), Path("/www/sites/aiwuxian.cc/app"),
            Path("/opt/1panel/www/sites/aiwuxian.cc/index/app"))
DL_LOG_RE = re.compile(
    r'^\s*(?P<ip>\S+)\s+[^"]*?(?:\[(?P<stamp>[^\]"]*)\]\s+)?'
    r'"GET\s+(?P<path>/app/[^\s?"]+\.(?P<ext>apk|exe|zip|appimage|tar\.gz|tgz|deb|rpm))(?=[?\s"])[^"]*"\s+'
    r'(?P<status>200|206)\s+(?P<size>[0-9]{1,20})(?=\s|$)'
    r'(?:\s+"[^"]*"\s+"(?P<ua>[^"]*)")?', re.IGNORECASE)
DL_BAD_UA = re.compile(
    r"wuxianreleasesync/|bot|spider|crawl|scrap|slurp|archiver|indexer|scanner|monitor|uptime|"
    r"headless|lighthouse|pagespeed|preview|python-requests|python-urllib|aiohttp|httpx|"
    r"go-http-client|axios|node-fetch|libwww-perl|zgrab|censys|shodan|nuclei|nikto|"
    r"httrack|masscan|urlscan|archive\.org|mirroring|securityscan|puppeteer|playwright", re.I)
DL_FRAGMENT_SECONDS = 1800
DL_DEDUP_SECONDS = 21600
DL_RETENTION_SECONDS = 86400

# Storage & anti-flood hard caps (prevents disk or memory exhaustion)
MAX_FEEDBACK_ITEMS = 500
MAX_FEEDBACK_BODY_BYTES = 256 * 1024
MAX_LOG_B64 = 200 * 1024
MAX_LOG_BYTES = 512 * 1024
MAX_LOGS_TOTAL_BYTES = 50 * 1024 * 1024
MAX_STORE_BYTES = 2 * 1024 * 1024  # 2 MB hard cap
RATE_LIMIT_PER_HOUR = 6
DUP_WINDOW_SECONDS = 600


def _init_storage():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not TOKEN_FILE.exists():
        TOKEN_FILE.write_text(secrets.token_urlsafe(24) + "\n", encoding="utf-8")
        os.chmod(TOKEN_FILE, 0o600)
    return TOKEN_FILE.read_text(encoding="utf-8").strip()


# CLI operations never initialize the feedback store or create an admin token.
ADMIN_TOKEN = _init_storage() if __name__ != "__main__" else None

LOCK = threading.Lock()
RATE_WINDOW = {}   # ip -> [timestamps]
RECENT_DUP = {}    # (ip, sha1) -> timestamp
TZ_CN = timezone(timedelta(hours=8))
STATS_CACHE = {"at": 0.0, "payload": None}
# Only scheduling is process-local. Download counts always come from download_stats.json.
GH_CACHE = {"next_at": 0.0, "refreshing": False}
_STATS_COUNTERS = ("log_inode", "log_offset", "site_android", "site_pc", "site_linux",
                   "gh_counted_android", "gh_counted_pc", "gh_counted_linux")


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


def _new_stats():
    return {
        **dict.fromkeys(_STATS_COUNTERS, 0),
        "gh_raw_assets": {}, "recent_dl": {}, "recent_bytes": {}, "recent_paths": {}, "sweep_ips": {},
    }


def _load_stats():
    try:
        st = json.loads(STATS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _new_stats()
    if not isinstance(st, dict):
        raise ValueError("Invalid download statistics")
    # A legacy snapshot already includes the observed asset counts. Carry them
    # forward once as both credits and baselines, without the old max_* floor.
    if "gh_raw_assets" not in st:
        old = st.pop("gh_assets", {})
        if not isinstance(old, dict):
            raise ValueError("Invalid historical GitHub assets")
        st["gh_raw_assets"] = {}
        for platform in PLATFORMS:
            st["gh_counted_" + platform] = max(0, int(st.pop("gh_archived_" + platform, 0)))
            st.pop("max_" + platform, None)
        for key, item in old.items():
            if not isinstance(item, dict) or item.get("platform") not in PLATFORMS:
                raise ValueError("Invalid historical GitHub asset")
            count = max(0, int(item["count"]))
            st["gh_raw_assets"][key] = count
            st["gh_counted_" + item["platform"]] += count
        st["recent_dl"] = {}  # Old keys contained paths rather than platforms.
    if not isinstance(st["gh_raw_assets"], dict):
        raise ValueError("Invalid GitHub baselines")
    for key in _STATS_COUNTERS:
        st[key] = max(0, int(st.get(key, 0)))
    for key in ("recent_dl", "recent_bytes", "recent_paths", "sweep_ips"):
        if not isinstance(st.get(key), dict):
            st[key] = {}
    return st


@contextmanager
def _ledger_lock():
    # The CLI and running HTTP service have separate threading.Lock objects.
    # On the Linux server, lock the stable directory inode across os.replace.
    if os.name != "posix":
        yield
        return
    import fcntl
    fd = os.open(STATS_FILE.parent, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _save_stats(st):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=STATS_FILE.parent,
                                         prefix=".download_stats-", delete=False) as out:
            tmp = out.name
            json.dump(st, out, ensure_ascii=False, indent=2)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, STATS_FILE)
        tmp = None
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass


def _classify_download_platform(name_or_path: str):
    name = name_or_path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if (not name.startswith(("wuxianlyric", "limbuslyric")) or "community" in name
            or name.endswith((".sha256", ".sig", ".asc", ".txt", ".json", ".blockmap"))):
        return None
    if name.endswith(".apk"):
        return "android"
    if name.endswith((".appimage", ".tar.gz", ".tgz", ".deb", ".rpm")) or (
            name.endswith(".zip") and "linux" in name):
        return "linux"
    if name.endswith((".exe", ".zip")):
        return "pc"
    return None


def _allowed_download_ua(ua, platform):
    ua = (ua or "").strip().lower()
    if not ua or ua == "-" or DL_BAD_UA.search(ua):
        return False
    if "okhttp/" in ua and platform != "android":
        return False
    if ("curl/" in ua or "wget/" in ua) and platform != "linux":
        return False
    return True


def _minimum_download_bytes(path):
    # Only look up the exact public asset, never walk the filesystem or follow
    # a URL outside the configured web root.
    for root in DL_ROOTS:
        try:
            file = (root / path[len("/app/"):]).resolve()
            file.relative_to(root.resolve())
            if file.is_file():
                size = file.stat().st_size
                if size > 0:
                    return (size * 4 + 4) // 5
        except (OSError, ValueError, RuntimeError):
            continue
    name = path.rsplit("/", 1)[-1].lower()
    if name.endswith(".exe") and "legacy_win32" in name:
        return 150_000
    return 5_000_000 if name.endswith(".apk") else 10_000_000


def _site_hit(st, m, sizes):
    path = unquote(m["path"])
    if ("\\" in path or "\x00" in path or any(p in ("", ".", "..") for p in path[1:].split("/"))):
        return "non_package"
    platform = _classify_download_platform(path)
    if not platform:
        return "non_package"
    if not _allowed_download_ua(m["ua"], platform):
        return "ua"
    if path not in sizes:
        sizes[path] = _minimum_download_bytes(path)
    try:
        ts = datetime.strptime(m["stamp"] or "", "%d/%b/%Y:%H:%M:%S %z").timestamp()
    except (ValueError, OverflowError, OSError):
        return "invalid_time"

    ip = m["ip"]
    size = int(m["size"])
    if m["status"] == "206":
        # Anchor the window at the first fragment, even across log refreshes.
        key = f"{ip}|{path}"
        fragments = st.setdefault("recent_bytes", {})
        start, previous = fragments.get(key, (ts, 0))
        if abs(ts - start) > DL_FRAGMENT_SECONDS:
            start, previous = ts, 0
        size += previous
        fragments[key] = [start, size]
    if size < sizes[path]:
        return "size"

    blocked = st["sweep_ips"].get(ip)
    if blocked is not None:
        if ts < blocked + DL_RETENTION_SECONDS:
            return "sweep"
        del st["sweep_ips"][ip]
    # Inspect distinct URLs BEFORE platform dedup so three Linux variants
    # still identify a sweep. Ignore query strings, including cache busters.
    paths = {p: t for p, t in st["recent_paths"].get(ip, {}).items()
             if abs(ts - t) <= DL_DEDUP_SECONDS}
    paths[path] = max(ts, paths.get(path, ts))
    if len(paths) >= 3:
        st["sweep_ips"][ip] = max(paths.values())
        st["recent_paths"].pop(ip, None)
        return "sweep"
    st["recent_paths"][ip] = paths
    key = f"{ip}|{platform}"
    last = st["recent_dl"].get(key)
    st["recent_dl"][key] = max(last, ts) if last is not None else ts
    if last is not None and abs(ts - last) <= DL_DEDUP_SECONDS:
        return "dedup"
    st["site_" + platform] += 1
    return "accepted"


def _refresh_site_downloads(st, audit=None):
    """Replay from the ledger cursor. A full audit requires a readable log."""
    for key in ("recent_dl", "recent_bytes", "recent_paths", "sweep_ips"):
        st.setdefault(key, {})
    dirty = False
    try:
        stream = ACCESS_LOG.open("rb")
    except OSError:
        if audit is not None:
            raise
        stream = None
    if stream is not None:
        with stream:
            stat = os.fstat(stream.fileno())
            offset = st["log_offset"] if stat.st_ino == st["log_inode"] else 0
            stream.seek(offset if offset <= stat.st_size else 0)
            sizes = {}
            while stream.tell() < stat.st_size:
                line = stream.readline()
                if not line:
                    break
                m = DL_LOG_RE.match(line.decode("utf-8", errors="replace"))
                if not m:
                    continue
                result = _site_hit(st, m, sizes)
                if audit is not None:
                    audit["raw"] += 1
                    audit[result] += 1
            cursor = (stat.st_ino, stream.tell())
            dirty = cursor != (st["log_inode"], st["log_offset"])
            st["log_inode"], st["log_offset"] = cursor

    # Prune after replay so even an old log can be audited chronologically.
    cutoff = time.time() - DL_RETENTION_SECONDS
    for key in ("recent_dl", "sweep_ips"):
        records = st[key]
        st[key] = {k: t for k, t in records.items() if t >= cutoff}
        dirty |= len(st[key]) != len(records)
    fragments = st["recent_bytes"]
    st["recent_bytes"] = {k: v for k, v in fragments.items() if v[0] >= cutoff}
    dirty |= len(st["recent_bytes"]) != len(fragments)
    for ip, paths in list(st["recent_paths"].items()):
        if not paths or max(paths.values()) < cutoff:
            del st["recent_paths"][ip]
            dirty = True
    return dirty


def _active_releases(releases):
    # Rank numeric versions within each channel, independently of API order.
    latest = {}
    for release in releases:
        if release.get("draft"):
            continue
        tag = str(release.get("tag_name") or "").strip().lower()
        match = re.fullmatch(r"(android-v|v)(\d+(?:\.\d+)+)(.*)", tag)
        if not match:
            continue
        version = tuple(map(int, match[2].split(".")))
        if match[1] == "android-v":
            channel = "android"
        elif version[0] == 3:
            channel = "v3"
        elif version[0] == 2 and not release.get("prerelease") and not re.search(
                r"(alpha|beta|pre|preview|rc|dev|nightly)", match[3]):
            channel = "v2"
        else:
            continue
        rank = (version, not release.get("prerelease"), release.get("published_at") or "")
        if channel not in latest or rank > latest[channel][0]:
            latest[channel] = (rank, release)
    return [entry[1] for entry in latest.values()]


def _refresh_github_downloads():
    """Fetch active release observations outside the ledger lock."""
    req = urllib.request.Request(
        GITHUB_RELEASES_API,
        headers={"User-Agent": "LimbusLyric-Stats/1.0", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=4) as resp:
        releases = json.loads(resp.read())
    if not isinstance(releases, list):
        raise ValueError("Invalid GitHub releases response")
    observations = {}
    for release in _active_releases(releases):
        release_id = str(release.get("id") or release["tag_name"])
        for asset in release.get("assets") or []:
            platform = _classify_download_platform(str(asset.get("name") or ""))
            if not platform:
                continue
            key = str(asset.get("id") or "")
            if not key.isdecimal():
                continue
            count = max(0, int(asset["download_count"]))
            observations[key] = {"platform": platform, "count": count, "release": release_id}
    return observations


def _credit_github(st, observations):
    raw = st["gh_raw_assets"]
    groups = {}
    dirty = False
    for key, item in observations.items():
        key = str(key)
        count = item["count"]
        if key in raw and count <= raw[key]:
            # A delayed response must not rewind a more recent baseline.
            continue
        delta = count - raw.get(key, 0)
        raw[key] = count
        dirty = True
        if delta > 0:
            release = item.get("release", item.get("release_id", ""))
            groups.setdefault(release, []).append((item["platform"], delta))

    increases = [delta for group in groups.values() for _, delta in group]
    common = min(increases) if len(groups) >= 2 and len(increases) >= 5 else 0
    for group in groups.values():
        # Overlapping sweeps share a floor. Never subtract the same noise twice.
        floor = min(delta for _, delta in group) if len(group) >= 4 else common
        for platform, delta in group:
            st["gh_counted_" + platform] += delta - floor
    return dirty


def _stats_payload(st):
    site = sum(st["site_" + p] for p in PLATFORMS)
    github = sum(st["gh_counted_" + p] for p in PLATFORMS)
    totals = {p: st["site_" + p] + st["gh_counted_" + p] for p in PLATFORMS}
    return {"ok": True, "total": site + github, **totals, "site_total": site, "github_total": github}


def _merge_download_stats(observations):
    """Called under LOCK. No observation (including a failed poll) removes credits."""
    with _ledger_lock():
        st = _load_stats()
        dirty = _refresh_site_downloads(st)
        if _credit_github(st, observations or {}) or dirty:
            _save_stats(st)
        return _stats_payload(st)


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


def _parse_gh_seed(value):
    if not re.fullmatch(r"[0-9]+,[0-9]+,[0-9]+", value):
        raise argparse.ArgumentTypeError("请按 android,pc,linux 顺序填写三个非负整数")
    return tuple(map(int, value.split(",")))


def _replay_log():
    st = _new_stats()
    audit = dict.fromkeys(("raw", "non_package", "ua", "size", "invalid_time",
                           "dedup", "sweep", "accepted"), 0)
    _refresh_site_downloads(st, audit)
    return st, audit


def _main():
    global ADMIN_TOKEN
    parser = argparse.ArgumentParser(description="无限歌词反馈服务与下载统计")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--audit-log", action="store_true", help="只读回放当前 access.log，输出过滤明细")
    actions.add_argument("--recalibrate", action="store_true", help="重算站内下载并重设 GitHub 计数基线")
    parser.add_argument("--gh-seed", type=_parse_gh_seed, metavar="ANDROID,PC,LINUX",
                        help="校准时保留的 GitHub 下载量，默认 0,0,0")
    args = parser.parse_args()
    if args.gh_seed is not None and not args.recalibrate:
        parser.error("--gh-seed 仅可与 --recalibrate 一起使用")
    if args.audit_log or args.recalibrate:
        try:
            if args.audit_log:
                st, audit = _replay_log()
            else:
                observations = _refresh_github_downloads()
                if not observations:
                    raise ValueError("未取得有效的 GitHub 安装包基线，取消校准")
                STATS_FILE.parent.mkdir(parents=True, exist_ok=True)
                with _ledger_lock():
                    st, audit = _replay_log()
                    st["gh_raw_assets"] = {key: item["count"] for key, item in observations.items()}
                    for platform, seed in zip(PLATFORMS, args.gh_seed or (0, 0, 0)):
                        st["gh_counted_" + platform] = seed
                    _save_stats(st)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            parser.exit(1, f"下载统计操作失败，未覆盖账本。{exc}\n")
        print(json.dumps({"log": audit, "stats": _stats_payload(st)}, ensure_ascii=False, indent=2))
        return

    ADMIN_TOKEN = _init_storage()
    srv = ThreadingHTTPServer(("127.0.0.1", 18910), Handler)
    srv.serve_forever()


if __name__ == "__main__":
    _main()
