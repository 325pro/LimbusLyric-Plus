"""Daily diagnostic logger, smart noise folding, redaction, and feedback GZIP bundler."""

from __future__ import annotations

import base64
import datetime
import gzip
import logging
import os
import re
import sys
import threading
import traceback
from pathlib import Path

from .config import get_logs_dir

MAX_LOG_B64_BYTES = 195 * 1024  # Official feedback server cap is 200 KB Base64
MAX_RAW_LOG_UTF8_BYTES = 480 * 1024  # Strictly below server's 512 KiB decompressed cap
MAX_RAW_LOG_CHARS = 240_000
MAX_SUMMARY_CHARS = 160

_SENSITIVE_KEY = (
    r"(?:[\w.-]*[-_])?"
    r"(?:token|api[_-]?key|access[_-]?key|mcp[_-]?key|secret|password|passwd|"
    r"set-cookie|cookie|authorization|session(?:id|[_-]?id|[_-]?token)?)"
    r"(?:[-_][\w.-]*)?"
)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # JSON / double-quoted key-value pairs (e.g. "token":"...", "cookie":"a=1; b=2", "authorization":"Bearer ...")
    (re.compile(rf'(?i)("{_SENSITIVE_KEY}"\s*:\s*")((?:\\.|[^"\\\r\n])+)(")'), r"\1<REDACTED>\3"),
    # Single-quoted dict key-value pairs (e.g. 'token': '...', 'Cookie': 'a=1; b=2')
    (re.compile(rf"(?i)('{_SENSITIVE_KEY}'\s*:\s*')((?:\\.|[^'\\\r\n])+)(')"), r"\1<REDACTED>\3"),
    # Full multi-part HTTP Cookie / Set-Cookie header values (rest of line, non-quoted)
    (re.compile(r"(?i)(\b(?:set-)?cookie\s*:\s*)(?![\"'])[^\r\n]+"), r"\1<REDACTED>"),
    # Authorization headers (Bearer / Basic / Token / Digest / raw)
    (re.compile(r"(?i)(\bauthorization\s*[:=]\s*(?:(?:bearer|basic|token|digest)\s+)?)[^\s\"',;}]+"), r"\1<REDACTED>"),
    # Generic key=value or key: value tokens/secrets
    (re.compile(r"(?i)(\b(?:token|api[_-]?key|access[_-]?key|secret|password|passwd|cookie|session(?:[_-]?id)?)\s*[:=]\s*[\"']?)[^\s\"',;&}]{4,}"), r"\1<REDACTED>"),
    # Query-string secrets
    (re.compile(r"(?i)([?&](?:token|key|api[_-]?key|secret|auth|cookie|session|password)=)[^&\s\"']+"), r"\1<REDACTED>"),
)


def _slice_utf8_prefix(raw: bytes, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(raw) <= limit:
        return raw.decode("utf-8", errors="replace")
    return raw[:limit].decode("utf-8", errors="ignore")


def _slice_utf8_suffix(raw: bytes, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(raw) <= limit:
        return raw.decode("utf-8", errors="replace")
    start = len(raw) - limit
    while start < len(raw) and (raw[start] & 0xC0) == 0x80:
        start += 1
    return raw[start:].decode("utf-8", errors="replace")


def _truncate_utf8_budget(text: str, max_bytes: int) -> str:
    """Trim text to strictly <= max_bytes UTF-8 bytes, keeping startup header and recent tail."""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    marker = "\n\n... [middle truncated to fit feedback budget] ...\n\n"
    marker_bytes = marker.encode("utf-8")
    avail = max(0, max_bytes - len(marker_bytes))
    if avail < 64:
        return _slice_utf8_suffix(encoded, max_bytes)
    head_budget = min(40 * 1024, avail // 4)
    tail_budget = avail - head_budget
    out = _slice_utf8_prefix(encoded, head_budget) + marker + _slice_utf8_suffix(encoded, tail_budget)
    while len(out.encode("utf-8")) > max_bytes and tail_budget > 0:
        tail_budget = max(0, tail_budget - 64)
        out = _slice_utf8_prefix(encoded, head_budget) + marker + _slice_utf8_suffix(encoded, tail_budget)
    return out


def _home_patterns() -> list[re.Pattern[str]]:
    home = str(Path.home())
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    pats: list[re.Pattern[str]] = []
    if home and len(home) >= 3:
        pats.append(re.compile(re.escape(home), re.IGNORECASE if sys.platform == "win32" else 0))
        fwd = home.replace("\\", "/")
        if fwd != home:
            pats.append(re.compile(re.escape(fwd), re.IGNORECASE if sys.platform == "win32" else 0))
    if user and len(user) >= 2:
        pats.append(re.compile(rf"(/home/|/Users/|C:\\Users\\){re.escape(user)}(?=[\\/]|$)", re.IGNORECASE))
    return pats


def redact_log_text(text: str) -> str:
    """Strip local user home paths, tokens, cookies, and API keys from log text."""
    out = str(text or "")
    for pat in _home_patterns():
        out = pat.sub("<HOME>", out)
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def fold_repetitive_lines(lines: list[str]) -> list[str]:
    """Fold consecutive identical/high-frequency diagnostic lines while keeping crashes."""
    folded: list[str] = []
    prev_sig = ""
    prev_line = ""
    repeat_count = 0
    ts_prefix = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\s*")
    for line in lines:
        sig = ts_prefix.sub("", line).strip()
        if sig and sig == prev_sig and "Traceback" not in sig and "ERROR" not in sig:
            repeat_count += 1
            continue
        if repeat_count > 0:
            folded.append(f"... (repeated {repeat_count} similar lines folded)")
            repeat_count = 0
        folded.append(line)
        prev_sig = sig
        prev_line = line
    if repeat_count > 0 and prev_line:
        folded.append(f"... (repeated {repeat_count} similar lines folded)")
    return folded


class DailyLogManager:
    """Thread-safe daily log file manager and official feedback attachment builder."""

    def __init__(self, logs_dir: Path | None = None) -> None:
        self.logs_dir = logs_dir or get_logs_dir()
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._logger = logging.getLogger("wuxian_lyric")
        self._logger.setLevel(logging.INFO)
        self._install_file_handler()

    def today_log_path(self) -> Path:
        day = datetime.date.today().isoformat()
        return self.logs_dir / f"wuxian_{day}.log"

    def _install_file_handler(self) -> None:
        path = self.today_log_path()
        for h in list(self._logger.handlers):
            if getattr(h, "_wuxian_daily_path", None) == str(path):
                return
            if getattr(h, "_wuxian_daily", False):
                self._logger.removeHandler(h)
                try:
                    h.close()
                except Exception:
                    pass
        handler = logging.FileHandler(path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        setattr(handler, "_wuxian_daily", True)
        setattr(handler, "_wuxian_daily_path", str(path))
        self._logger.addHandler(handler)

    def info(self, msg: str, *args: object) -> None:
        with self._lock:
            self._install_file_handler()
            self._logger.info(msg, *args)

    def warning(self, msg: str, *args: object) -> None:
        with self._lock:
            self._install_file_handler()
            self._logger.warning(msg, *args)

    def error(self, msg: str, *args: object) -> None:
        with self._lock:
            self._install_file_handler()
            self._logger.error(msg, *args)

    def install_exception_hook(self) -> None:
        orig_hook = sys.excepthook

        def _hook(exc_type, exc_val, exc_tb):
            formatted = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
            self.error("Unhandled exception:\n%s", formatted)
            orig_hook(exc_type, exc_val, exc_tb)

        sys.excepthook = _hook

    def collect_today_redacted_text(self) -> tuple[str, str]:
        """Return (redacted_text, short_summary) preserving startup header + tail + errors."""
        path = self.today_log_path()
        if not path.exists():
            return "", "今日暂无日志记录"
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return "", "读取今日日志失败"
        lines = raw.splitlines()
        folded = fold_repetitive_lines(lines)
        redacted = redact_log_text("\n".join(folded))
        if len(redacted) > MAX_RAW_LOG_CHARS:
            head = redacted[:40_000]
            tail = redacted[-(MAX_RAW_LOG_CHARS - 40_100):]
            redacted = head + "\n\n... [middle truncated to fit feedback budget] ...\n\n" + tail
        # Enforce strict UTF-8 byte budget (protects CJK/multi-byte logs from exceeding server's 512 KiB cap)
        if len(redacted.encode("utf-8")) > MAX_RAW_LOG_UTF8_BYTES:
            redacted = _truncate_utf8_budget(redacted, MAX_RAW_LOG_UTF8_BYTES)
        err_count = sum(1 for ln in folded if "[ERROR]" in ln or "Traceback" in ln)
        summary = f"{path.name} · {len(lines)} 行（折叠后 {len(folded)} 行，异常 {err_count} 处）"
        return redacted, summary[:MAX_SUMMARY_CHARS]

    def build_feedback_attachment(self) -> tuple[str, str, str]:
        """Build (redacted_preview_text, gzip_base64_str, summary) within UTF-8 & 200 KB Base64 caps."""
        text, summary = self.collect_today_redacted_text()
        if not text.strip():
            return "", "", summary
        text = _truncate_utf8_budget(text, MAX_RAW_LOG_UTF8_BYTES)
        encoded = text.encode("utf-8")
        gz = gzip.compress(encoded, compresslevel=9)
        b64 = base64.b64encode(gz).decode("ascii")
        while len(b64) > MAX_LOG_B64_BYTES and len(encoded) > 4096:
            # Keep startup header + most recent tail while strictly staying within UTF-8 byte budget
            target_bytes = max(4096, int(len(encoded) * 0.72))
            text = _truncate_utf8_budget(text, target_bytes)
            encoded = text.encode("utf-8")
            gz = gzip.compress(encoded, compresslevel=9)
            b64 = base64.b64encode(gz).decode("ascii")
        return text, b64, summary


_GLOBAL_LOGGER: DailyLogManager | None = None


def get_logger() -> DailyLogManager:
    global _GLOBAL_LOGGER
    if _GLOBAL_LOGGER is None:
        _GLOBAL_LOGGER = DailyLogManager()
    return _GLOBAL_LOGGER
