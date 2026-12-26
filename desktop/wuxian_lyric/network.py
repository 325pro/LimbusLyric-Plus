"""HTTP utilities with ProxyError-only direct fallback and SSRF-safe cover downloads."""

from __future__ import annotations

import ipaddress
import os
import socket
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

from .version import APP_EN_NAME, APP_VERSION

DEFAULT_HEADERS = {
    "User-Agent": f"{APP_EN_NAME}/{APP_VERSION}",
}
MAX_COVER_BYTES = 4 * 1024 * 1024  # 4 MiB
MAX_REDIRECTS = 4

_LOCAL_PROXY_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0"})


def _active_env_proxy_for_url(url: str, kwargs: dict[str, Any]) -> str:
    """Return the active environment proxy URL for `url`, or empty string if none applies."""
    if "proxies" in kwargs:
        return ""
    try:
        if requests.utils.should_bypass_proxies(url, no_proxy=None):
            return ""
    except Exception:
        pass
    scheme = (urlparse(url).scheme or "http").lower()
    # Explicitly inspect standard env vars first (respects uppercase/lowercase precedence)
    env_candidates = (
        f"{scheme.upper()}_PROXY",
        f"{scheme}_proxy",
        "ALL_PROXY",
        "all_proxy",
    )
    for key in env_candidates:
        val = (os.environ.get(key) or "").strip()
        if val:
            return val
    try:
        env_proxies = requests.utils.get_environ_proxies(url)
        val = (env_proxies.get(scheme) or env_proxies.get("all") or "").strip()
        if val:
            return val
    except Exception:
        pass
    return ""


def _is_local_or_unreachable_proxy(proxy_url: str, exc: BaseException) -> bool:
    """Check if an active proxy URL points to a local or unreachable endpoint."""
    raw = proxy_url if "://" in proxy_url else f"http://{proxy_url}"
    parsed = urlparse(raw)
    host = (parsed.hostname or "").strip().lower()
    port = parsed.port or (1080 if parsed.scheme.startswith("socks") else 80)

    if host in _LOCAL_PROXY_HOSTS:
        return True
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_unspecified:
            return True
    except ValueError:
        pass

    err_low = str(exc).lower()
    if host and host in err_low:
        return True
    if any(tok in err_low for tok in ("proxy", "socks", "tunnel", "connection refused", "unreachable")):
        return True

    if host:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return False
        except OSError:
            return True
    return False


def request_with_proxy_fallback(
    method: str,
    url: str,
    *,
    timeout: float | tuple[float, float] = (5.0, 12.0),
    headers: dict[str, str] | None = None,
    **kwargs: Any,
) -> requests.Response:
    """Perform an HTTP request; on dead/unreachable proxy, retry ONCE direct (trust_env=False).

    CRITICAL SAFETY INVARIANTS:
    - Never retries ReadTimeout / HTTP errors on non-idempotent POST.
    - Never disables or weakens TLS certificate verification (`verify` is preserved untouched).
    - Retries strictly on `ProxyError`, or on non-SSL `ConnectionError` when active
      HTTP_PROXY/HTTPS_PROXY/ALL_PROXY env vars point to a local/unreachable proxy.
    """
    merged_headers = dict(DEFAULT_HEADERS)
    if headers:
        merged_headers.update(headers)
    try:
        with requests.Session() as sess:
            return sess.request(method, url, timeout=timeout, headers=merged_headers, **kwargs)
    except requests.exceptions.ProxyError:
        with requests.Session() as direct_sess:
            direct_sess.trust_env = False
            return direct_sess.request(method, url, timeout=timeout, headers=merged_headers, **kwargs)
    except requests.exceptions.SSLError:
        raise
    except requests.exceptions.ConnectionError as exc:
        active_proxy = _active_env_proxy_for_url(url, kwargs)
        if active_proxy and _is_local_or_unreachable_proxy(active_proxy, exc):
            with requests.Session() as direct_sess:
                direct_sess.trust_env = False
                return direct_sess.request(method, url, timeout=timeout, headers=merged_headers, **kwargs)
        raise


def _is_public_http_target(url: str) -> tuple[bool, str]:
    """Validate URL scheme and verify resolved IPs are strictly global/public."""
    try:
        parsed = urlparse(url)
    except Exception:
        return False, "invalid url"
    if parsed.scheme not in ("http", "https"):
        return False, f"blocked scheme: {parsed.scheme}"
    host = (parsed.hostname or "").strip()
    if not host or parsed.username or parsed.password:
        return False, "invalid host or credentials in url"
    if host.lower() in ("localhost", "localhost.localdomain"):
        return False, "localhost blocked"
    # Direct IP literal check
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            return False, f"non-global ip: {ip}"
        return True, ""
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError:
        # Allow proxy-resolved DNS (e.g., Fake-IP environments) when host isn't private literal,
        # but reject .local/.internal/.lan suffixes.
        lowered = host.lower()
        if lowered.endswith((".local", ".internal", ".lan", ".home", ".arpa")):
            return False, "private dns suffix"
        return True, ""
    for info in infos:
        sockaddr = info[4]
        try:
            ip = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        # Note: 198.18.0.0/15 (RFC 2544) & 2001:2::/48 (RFC 5180) are used by Clash/mihomo/sing-box
        # TUN Fake-IP DNS; loopback/LAN/ULA/link-local/metadata addresses remain strictly blocked.
        if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            return False, f"blocked ip: {ip}"
        is_fake_ip_v4 = ip.version == 4 and ip in ipaddress.ip_network("198.18.0.0/15")
        is_fake_ip_v6 = ip.version == 6 and ip in ipaddress.ip_network("2001:2::/48")
        if ip.is_private and not (is_fake_ip_v4 or is_fake_ip_v6):
            return False, f"private ip: {ip}"
    return True, ""


def fetch_remote_cover_bytes(
    url: str,
    *,
    allow_localhost: bool = False,
    timeout: float = 8.0,
    max_bytes: int = MAX_COVER_BYTES,
) -> bytes:
    """Safely download album cover bytes with redirect revalidation, size cap, and ProxyError fallback."""
    current_url = str(url or "").strip()
    if not current_url:
        return b""
    for _ in range(MAX_REDIRECTS + 1):
        parsed = urlparse(current_url)
        is_local = (parsed.hostname or "").lower() in ("127.0.0.1", "localhost", "::1")
        if is_local and allow_localhost:
            ok = parsed.scheme in ("http", "https")
        else:
            ok, _ = _is_public_http_target(current_url)
        if not ok:
            return b""
        try:
            resp = request_with_proxy_fallback(
                "GET",
                current_url,
                timeout=(4.0, timeout),
                allow_redirects=False,
                stream=True,
            )
        except Exception:
            return b""
        try:
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("Location") or ""
                if not loc:
                    return b""
                current_url = urljoin(current_url, loc)
                continue
            if resp.status_code != 200:
                return b""
            cl = resp.headers.get("Content-Length")
            if cl and cl.isdigit() and int(cl) > max_bytes:
                return b""
            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    return b""
                chunks.append(chunk)
            return b"".join(chunks)
        finally:
            resp.close()
    return b""
