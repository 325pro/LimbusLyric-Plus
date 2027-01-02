"""SPlayer-Next AI assistant bridge support: relay, commands, reviews and TTML storage.

Pure standard library plus existing core/config helpers.  No Qt/PySide6 imports.
"""
from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import select
import shutil
import socket
import ssl
import sys
import threading
import time
import uuid
import zlib
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit
from urllib.request import (
    HTTPHandler,
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
    getproxies,
)

from ..config import get_config_dir

_log = logging.getLogger(__name__)

_AI_RELAY_LIMIT = 4 * 1024 * 1024
_AI_RELAY_ID = re.compile(r"[a-f0-9]{32}")
_AI_RELAY_HEADERS = frozenset({"content-type", "authorization", "x-api-key", "anthropic-version", "accept"})
_AI_RELAY_FAKE_IP = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("fc00::/18"),
    ipaddress.ip_network("2001:2::/48"),
)
_AI_DNS_SLOTS = threading.BoundedSemaphore(4)


class SPlayerAiError(Exception):
    """An HTTP/API error with a stable machine-readable code."""

    def __init__(self, status: int, error: str):
        super().__init__(error)
        self.status = int(status)
        self.error = str(error)


# ---------------------------------------------------------------------------
# Small filesystem / JSON helpers
# ---------------------------------------------------------------------------

def _read_json_file(path, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return default


def _write_text_atomic(path, text: str, *, create_only: bool = False) -> bool:
    """Write UTF-8 text through a unique temp file and ``os.replace``."""
    path = str(path)
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    last_exc = None
    for attempt in range(3):
        tmp = "%s.%d.%d.%s.tmp" % (
            path,
            os.getpid(),
            threading.get_ident(),
            uuid.uuid4().hex[:8],
        )
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except Exception:
                    pass
            if not create_only:
                os.replace(tmp, path)
            elif os.name == "nt":
                os.rename(tmp, path)  # Fails if a competing writer created the file.
            else:
                os.link(tmp, path)
                os.unlink(tmp)
            return True
        except Exception as exc:
            last_exc = exc
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass
            if attempt < 2:
                try:
                    time.sleep(0.05 * (attempt + 1))
                except Exception:
                    pass
    if last_exc is not None:
        raise last_exc
    return False


def _atomic_write_json(path, payload) -> None:
    _write_text_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2))


def _dir_writable(directory) -> bool:
    """True only when a tiny probe file can really be created and removed."""
    try:
        path = str(directory or "").strip()
        if not path or not os.path.isdir(path):
            return False
        probe = os.path.join(path, ".limbus-lyric-%s.tmp" % uuid.uuid4().hex[:10])
        with open(probe, "wb") as fh:
            fh.write(b"")
        os.remove(probe)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# SPlayer local-lyric settings discovery
# ---------------------------------------------------------------------------

def _splayer_local_lyric_settings_candidates() -> list[str]:
    """Read-only candidate locations of SPlayer-Next's ``settings.json``."""
    out: list[str] = []

    def add(path: str) -> None:
        if path and path not in out:
            out.append(path)

    appdata = str(os.environ.get("APPDATA") or "").strip()
    if appdata:
        add(os.path.join(appdata, "SPlayer-Next", "settings.json"))
        add(os.path.join(appdata, "SPlayer-Next", "app-data", "config", "settings.json"))
    local = str(os.environ.get("LOCALAPPDATA") or "").strip()
    if local:
        add(os.path.join(local, "SPlayer-Next", "app-data", "config", "settings.json"))
        add(os.path.join(local, "Programs", "SPlayer-Next", "app-data", "config", "settings.json"))
    xdg = str(os.environ.get("XDG_CONFIG_HOME") or "").strip()
    if xdg:
        add(os.path.join(xdg, "SPlayer-Next", "app-data", "config", "settings.json"))
        add(os.path.join(xdg, "splayer-next", "app-data", "config", "settings.json"))
        add(os.path.join(xdg, "SPlayer-Next", "settings.json"))
        add(os.path.join(xdg, "splayer-next", "settings.json"))
    try:
        home = Path.home()
    except Exception:
        home = None
    if home is not None:
        add(str(home / ".config" / "SPlayer-Next" / "app-data" / "config" / "settings.json"))
        add(str(home / ".config" / "splayer-next" / "app-data" / "config" / "settings.json"))
        add(str(home / ".config" / "SPlayer-Next" / "settings.json"))
    try:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        add(os.path.join(exe_dir, "SPlayer-Next", "app-data", "config", "settings.json"))
        add(os.path.join(exe_dir, "..", "SPlayer-Next", "UserData", "app-data", "config", "settings.json"))
    except Exception:
        pass
    return out


def local_lyric_status() -> dict:
    """Inspect SPlayer-Next's local lyric directory configuration."""
    enabled, directories = False, []
    for settings_path in _splayer_local_lyric_settings_candidates():
        data = _read_json_file(settings_path, None)
        if not isinstance(data, dict):
            continue
        section = None
        containers = [data]
        nested = data.get("settings")
        if isinstance(nested, dict):
            containers.append(nested)
        for container in containers:
            candidate = container.get("localLyric", container.get("local_lyric"))
            if isinstance(candidate, dict):
                section = candidate
                break
        if section is None:
            continue
        enabled = section.get("enableLocalLyricOverride") is True
        values = section.get("repoDirs")
        if values is None:
            values = section.get("repo_dirs")
        if isinstance(values, str):
            values = [values]
        for value in values if isinstance(values, list) else ():
            if isinstance(value, dict):
                value = (
                    value.get("path")
                    or value.get("dir")
                    or value.get("root")
                    or value.get("value")
                )
            if not isinstance(value, str) or not value.strip():
                continue
            directory = os.path.normpath(os.path.expanduser(os.path.expandvars(value.strip())))
            if os.path.isabs(directory) and directory not in directories:
                directories.append(directory)
        break
    staging = str(get_config_dir() / "splayer_lyrics")
    writable = next((path for path in directories if _dir_writable(path)), "")
    return {
        "enabled": enabled,
        "repo_dirs": directories,
        "writable_dir": writable,
        "staging_dir": staging,
        "ready": bool(enabled and writable),
    }


# ---------------------------------------------------------------------------
# AI reply relay (SSRF-safe loopback helper for the SPlayer plugin)
# ---------------------------------------------------------------------------

def _relay_public_ip(address) -> bool:
    return (
        address.is_global
        and not address.is_multicast
        and not address.is_reserved
        and not address.is_link_local
        and not address.is_loopback
        and (
            address.version == 4
            or (
                not address.ipv4_mapped
                and not address.sixtofour
                and not address.teredo
                and not address.is_site_local
                and address not in ipaddress.IPv6Network("64:ff9b::/96")
            )
        )
    )


def _relay_public_hostname(host: str) -> bool:
    host = host.removesuffix(".")
    labels = host.split(".")
    return (
        len(host) <= 253
        and len(labels) >= 2
        and not host.endswith((".local", ".localhost", ".internal", ".home.arpa"))
        and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
        and not all(re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+)", label) for label in labels)
    )


def _relay_request(payload):
    if not isinstance(payload, dict):
        raise SPlayerAiError(400, "invalid-relay-payload")
    url = payload.get("url")
    if (
        not isinstance(url, str)
        or not 0 < len(url) <= 4096
        or not url.isascii()
        or re.search(r"[\x00-\x20\x7f\\]", url)
    ):
        raise SPlayerAiError(400, "relay-url-denied")
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
        if (
            not host
            or not re.fullmatch(r"[a-z0-9.:-]+", host)
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or port == 0
        ):
            raise ValueError
        local = host in ("localhost", "127.0.0.1", "::1")
        tls = parsed.scheme == "https"
        if not tls and not (local and parsed.scheme == "http"):
            raise ValueError
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if not local and (
            host.rstrip(".") == "localhost" or (literal and not _relay_public_ip(literal))
        ):
            raise ValueError
    except ValueError:
        raise SPlayerAiError(400, "relay-url-denied") from None

    headers = payload.get("headers")
    if not isinstance(headers, dict):
        raise SPlayerAiError(400, "invalid-relay-headers")
    outbound = {}
    redactions = set()
    try:
        for name, value in headers.items():
            if not isinstance(name, str):
                raise SPlayerAiError(400, "invalid-relay-headers")
            key = name.lower()
            if (
                key not in _AI_RELAY_HEADERS
                or key in outbound
                or not isinstance(value, str)
                or len(value) > 8192
                or re.search(r"[\x00-\x1f\x7f]", value)
            ):
                raise SPlayerAiError(400, "invalid-relay-headers")
            value.encode("latin-1")
            outbound[key] = value
            if key in ("authorization", "x-api-key") and value.strip():
                redactions.add(value.strip())
                if key == "authorization" and " " in value.strip():
                    redactions.add(value.strip().split(maxsplit=1)[1])
        for name, value in parse_qsl(parsed.query, max_num_fields=128):
            if value and name.lower() in ("key", "api-key", "api_key", "access_token", "token"):
                redactions.add(value)
        outbound.setdefault("content-type", "application/json")
        body = payload.get("body")
        if isinstance(body, str):
            body = json.loads(body)
        if not isinstance(body, dict):
            raise ValueError
        data = json.dumps(body, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")
        if len(data) > 524288:
            raise ValueError
        timeout = payload.get("timeoutSec")
        timeout = min(600, max(15, timeout)) if type(timeout) is int else 120
        return (url, data, dict(outbound)), (host, port or (443 if tls else 80), local, tls), tuple(redactions), timeout
    except SPlayerAiError:
        outbound.clear()
        raise
    except (ValueError, RecursionError, UnicodeError, TypeError):
        outbound.clear()
        raise SPlayerAiError(400, "invalid-relay-payload") from None


def _relay_proxy():
    for path in _splayer_local_lyric_settings_candidates():
        settings = _read_json_file(path, None)
        if not isinstance(settings, dict):
            continue
        system = settings.get("system")
        if not isinstance(system, dict):
            continue
        config = system.get("networkProxy")
        if not isinstance(config, dict):
            continue
        protocol = config.get("protocol")
        if protocol == "off" or config.get("enabled") is False or config.get("enable") is False:
            break
        host, port = config.get("host"), config.get("port")
        if (
            protocol not in ("http", "https")
            or not isinstance(host, str)
            or not re.fullmatch(r"[a-zA-Z0-9.:%\[\]-]+", host)
            or not re.fullmatch(r"[0-9]{1,5}", str(port))
            or not 1 <= int(port) <= 65535
        ):
            raise SPlayerAiError(400, "relay-proxy-unavailable")
        host = host[1:-1] if host.startswith("[") and host.endswith("]") else host
        return host, int(port), protocol == "https", None
    proxies = getproxies()
    value = proxies.get("https") or proxies.get("http")
    if not value:
        return None
    try:
        parsed = urlsplit(value if "://" in value else "http://" + value)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or not re.fullmatch(r"[a-z0-9.:%-]+", parsed.hostname)
            or parsed.port == 0
            or parsed.query
            or parsed.fragment
            or parsed.path not in ("", "/")
        ):
            raise ValueError
        authorization = None
        if parsed.username is not None:
            credentials = unquote(parsed.username) + ":" + unquote(parsed.password or "")
            authorization = base64.b64encode(credentials.encode("utf-8"))
        return parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), parsed.scheme == "https", authorization
    except (ValueError, UnicodeError):
        raise SPlayerAiError(400, "relay-proxy-unavailable") from None


def _relay_proxy_target(host: str, port: int) -> str:
    host = host.rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if not _relay_public_hostname(host):
            raise SPlayerAiError(400, "relay-url-denied") from None
        return "%s:%d" % (host, port)
    if not _relay_public_ip(address):
        raise SPlayerAiError(400, "relay-url-denied")
    return "[%s]:%d" % (host, port) if address.version == 6 else "%s:%d" % (host, port)


def _relay_dns(host, port, changed, result):
    addresses = []
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except Exception:
        pass
    finally:
        _AI_DNS_SLOTS.release()
    with changed:
        result.append(addresses)
        changed.notify_all()


def _relay_addresses(job, host, port, *, public_only: bool, allow_fake_ip: bool = False):
    if not public_only and host == "localhost":
        return [(socket.AF_INET, ("127.0.0.1", port)), (socket.AF_INET6, ("::1", port, 0, 0))]
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if public_only and not _relay_public_ip(literal):
            raise SPlayerAiError(400, "relay-url-denied")
        if literal.version == 4:
            return [(socket.AF_INET, (host, port))]
        if not getattr(literal, "scope_id", None):
            return [(socket.AF_INET6, (host, port, 0, 0))]

    # The OS resolver may block. Its thread sees only a hostname, port and reply slot.
    with job.condition:
        job.remaining()
        if not _AI_DNS_SLOTS.acquire(blocking=False):
            raise SPlayerAiError(400, "relay-dns-busy")
        result = []
        try:
            threading.Thread(
                target=_relay_dns,
                args=(host, port, job.condition, result),
                name="SPlayerAiRelayDNS",
                daemon=True,
            ).start()
        except Exception:
            _AI_DNS_SLOTS.release()
            raise
        while not result:
            job.condition.wait(job.remaining())
        job.remaining()
    addrs = []
    fake_ip_allowed = public_only and allow_fake_ip and _relay_public_hostname(host)
    for family, _, _, _, address in result[0]:
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        if public_only:
            ip = ipaddress.ip_address(address[0])
            if not (
                _relay_public_ip(ip)
                or (fake_ip_allowed and any(ip in network for network in _AI_RELAY_FAKE_IP))
            ):
                raise SPlayerAiError(400, "relay-url-denied")
        if (family, address) not in addrs and len(addrs) < 16:
            addrs.append((family, address))
    if not addrs:
        raise SPlayerAiError(400, "relay-unreachable")
    return addrs


def _relay_connect(job, addrs):
    import errno

    connecting = {errno.EINPROGRESS, errno.EALREADY, errno.EWOULDBLOCK}
    connecting.update(
        getattr(errno, name)
        for name in ("WSAEINPROGRESS", "WSAEWOULDBLOCK")
        if hasattr(errno, name)
    )
    for family, address in addrs:
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            job.watch(sock)
            sock.setblocking(False)
            result = sock.connect_ex(address)
            if result in connecting:
                while True:
                    _, writable, failed = select.select([], [sock], [sock], min(0.25, job.remaining()))
                    if writable or failed:
                        result = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                        break
            if result:
                raise OSError(result, "AI relay connection failed")
            return sock
        except OSError:
            sock.close()
        except BaseException:
            sock.close()
            raise
    raise SPlayerAiError(400, "relay-unreachable")


class _RelaySocket:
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
                raise OSError("AI relay write failed")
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


class _RelayTLS(_RelaySocket):
    """TLS over an already-connected stream, including an HTTPS proxy tunnel."""

    def __init__(self, outer, job, context, host):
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
            return b""

    def recv_into(self, buffer):
        try:
            return self._exchange(self.engine.read, len(buffer), buffer)
        except (self.ssl.SSLZeroReturnError, self.ssl.SSLEOFError):
            return 0


def _relay_tunnel(stream, authority, authorization):
    destination = authority.encode("ascii")
    preface = b"CONNECT " + destination + b" HTTP/1.1\r\nHost: " + destination + b"\r\n"
    if authorization:
        preface += b"Proxy-Authorization: Basic " + authorization + b"\r\n"
    stream.sendall(preface + b"\r\n")
    header = bytearray()
    while len(header) < 16384:
        byte = stream.recv(1)
        if not byte:
            break
        header += byte
        if header.endswith(b"\r\n\r\n"):
            if re.match(rb"HTTP/1\.[01] 200(?: |\r\n)", header):
                return
            break
    raise SPlayerAiError(400, "relay-proxy-unavailable")


def _relay_execute(job, prepared, target, redactions):
    import http.client
    from urllib.error import HTTPError

    host, port, local, tls = target
    proxy = None if local else _relay_proxy()
    authority = _relay_proxy_target(host, port) if proxy else None
    public_direct = not local and proxy is None
    addresses = _relay_addresses(
        job,
        *(proxy[:2] if proxy else (host, port)),
        public_only=public_direct,
        allow_fake_ip=public_direct and tls,
    )
    job.remaining()
    url, data, headers = prepared
    try:
        request = Request(url, data=data, headers=headers, method="POST")
    finally:
        headers.clear()

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            raise SPlayerAiError(400, "relay-redirect")

    def connection(dns_name, *, timeout, context=None, **_kwargs):
        conn = (
            http.client.HTTPConnection(dns_name, timeout=timeout)
            if not tls
            else http.client.HTTPSConnection(dns_name, timeout=timeout, context=context)
        )
        send = conn.request

        def connect():
            sock = _relay_connect(job, addresses)
            try:
                stream = _RelaySocket(sock, job)
                if proxy:
                    if proxy[2]:
                        stream = _RelayTLS(stream, job, context, proxy[0])
                    _relay_tunnel(stream, authority, proxy[3])
                if tls:
                    stream = _RelayTLS(stream, job, context, host.rstrip("."))
                conn.sock = stream
            except BaseException:
                sock.close()
                raise

        def send_and_clear(*args, **kwargs):
            try:
                return send(*args, **kwargs)
            finally:
                request.headers.clear()
                kwargs.get("headers", {}).clear()

        conn.connect = connect
        conn.request = send_and_clear
        return conn

    class PinnedHTTP(HTTPHandler):
        def http_open(self, req):
            return self.do_open(connection, req)

    class PinnedHTTPS(HTTPSHandler):
        def https_open(self, req):
            return self.do_open(connection, req, context=self._context)

    handlers = (PinnedHTTPS(context=ssl.create_default_context()),) if tls else (PinnedHTTP(),)
    opener = build_opener(ProxyHandler({}), NoRedirect(), *handlers)
    opener.addheaders = [
        (
            "User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        ),
        ("Accept", "application/json"),
    ]
    try:
        stream = opener.open(request, timeout=job.remaining())
    except HTTPError as exc:
        exc.close()
        if 300 <= exc.code < 400:
            raise SPlayerAiError(400, "relay-redirect") from None
        return {"status": exc.code, "body": ""}
    else:
        if 300 <= int(getattr(stream, "status", 0) or 0) < 400:
            try:
                stream.close()
            except Exception:
                pass
            raise SPlayerAiError(400, "relay-redirect")
        with stream:
            data = stream.read(_AI_RELAY_LIMIT + 1)
            if len(data) > _AI_RELAY_LIMIT:
                raise SPlayerAiError(400, "relay-response-too-large")
            body = data.decode("utf-8-sig", errors="replace")
            if redactions:
                if any(secret in body for secret in redactions):
                    raise SPlayerAiError(400, "relay-sensitive-response")
                try:
                    pending = [json.loads(body)]
                except (ValueError, RecursionError):
                    raise SPlayerAiError(400, "relay-invalid-response") from None
                while pending:
                    value = pending.pop()
                    if isinstance(value, str) and any(secret in value for secret in redactions):
                        raise SPlayerAiError(400, "relay-sensitive-response")
                    if isinstance(value, list):
                        pending.extend(value)
                    elif isinstance(value, dict):
                        pending.extend(value)
                        pending.extend(value.values())
            return {"status": stream.status, "body": body}
    finally:
        request.headers.clear()
        request.data = None


class _RelayJob:
    def __init__(self, condition, origin, timeout, now, request_key):
        self.condition = condition
        self.origin = origin
        self.token = secrets.token_hex(16)
        self.deadline = now + timeout
        self.last_poll = now
        self.request_key = request_key
        self.ack_deadline = None
        self.state = "running"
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
        if self.state != "running" or timeout <= 0:
            raise SPlayerAiError(400, "relay-timeout")
        return timeout

    def interrupt(self):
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


class SPlayerAiRelay:
    """Bounded loopback HTTP relay used by the SPlayer AI plugin."""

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
        job.token = ""
        job.state = "cancelled"
        job.result = None
        job.interrupt()

    def _sweep(self, now):
        for key, (_, expiry) in list(self.requests.items()):
            if expiry is not None and now >= expiry:
                del self.requests[key]
        for ident, job in list(self.jobs.items()):
            if now >= job.expiry():
                self._discard(ident)
            elif job.state == "running" and now >= job.deadline:
                job.state, job.result = "error", {"error": "relay-timeout"}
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
                next_check = min(
                    min(job.expiry(), job.deadline) if job.state == "running" else job.expiry()
                    for job in self.jobs.values()
                )
                self.changed.wait(max(0, next_check - now))
            self.reaper = None

    def start(self, origin, payload):
        try:
            request_id = payload.get("clientRequestId") if isinstance(payload, dict) else None
            if request_id is not None and (
                not isinstance(request_id, str) or not _AI_RELAY_ID.fullmatch(request_id)
            ):
                raise SPlayerAiError(400, "invalid-relay-request-id")
            prepared, target, redactions, timeout = _relay_request(payload)
        except Exception:
            raise
        origin = str(origin or "")
        request_key = (origin, request_id) if request_id is not None else None
        with self.changed:
            accepted = False
            try:
                if not self.running:
                    raise SPlayerAiError(503, "bridge-unavailable")
                now = time.monotonic()
                self._sweep(now)
                if request_key in self.requests:
                    ident, expiry = self.requests[request_key]
                    if expiry is not None:
                        raise SPlayerAiError(409, "relay-request-closed")
                    return {"ok": True, "id": ident, "jobToken": self.jobs[ident].token}
                if (
                    self.workers >= 4
                    or len(self.jobs) >= 8
                    or (request_key is not None and len(self.requests) >= 128)
                ):
                    raise SPlayerAiError(429, "relay-busy")
                if self.reaper is None:
                    reaper = threading.Thread(target=self._reap, name="SPlayerAiRelayCleanup", daemon=True)
                    reaper.start()
                    self.reaper = reaper
                ident = secrets.token_hex(16)
                job = _RelayJob(self.changed, origin, timeout, now, request_key)
                self.jobs[ident] = job
                if request_key is not None:
                    self.requests[request_key] = (ident, None)
                self.workers += 1
                try:
                    thread = threading.Thread(
                        target=self._run,
                        args=(job, prepared, target, redactions),
                        name="SPlayerAiRelayRequest",
                        daemon=True,
                    )
                    thread.start()
                except Exception:
                    self.workers -= 1
                    self._discard(ident)
                    raise
                accepted = True
                self.changed.notify_all()
                return {"ok": True, "id": ident, "jobToken": job.token}
            except SPlayerAiError:
                raise
            except Exception:
                raise SPlayerAiError(503, "bridge-unavailable") from None
            finally:
                if not accepted:
                    prepared[2].clear()

    def _run(self, job, prepared, target, redactions):
        state, result = "error", {"error": "relay-unreachable"}
        try:
            response = _relay_execute(job, prepared, target, redactions)
            state, result = "done", {"response": response}
        except SPlayerAiError as exc:
            state, result = "error", {"error": str(exc)}
        except Exception:
            pass
        finally:
            prepared[2].clear()
            del redactions
            with self.changed:
                if job.state == "running":
                    if time.monotonic() >= job.deadline:
                        state, result = "error", {"error": "relay-timeout"}
                    job.state, job.result = state, result
                job.interrupt()
                self.workers -= 1
                self.changed.notify_all()

    def _get(self, ident, origin, token):
        if not isinstance(ident, str) or not _AI_RELAY_ID.fullmatch(ident):
            raise SPlayerAiError(400, "invalid-relay-id")
        self._sweep(time.monotonic())
        job = self.jobs.get(ident)
        if (
            job is None
            or job.origin != str(origin or "")
            or not isinstance(token, str)
            or not _AI_RELAY_ID.fullmatch(token)
            or not hmac.compare_digest(job.token, token)
        ):
            raise SPlayerAiError(403, "invalid-relay-token")
        return job

    def poll(self, ident, origin, token, wait):
        with self.changed:
            job = self._get(ident, origin, token)
            if job.waiting:
                raise SPlayerAiError(429, "relay-busy")
            job.last_poll = time.monotonic()
            deadline = job.last_poll + max(0.0, float(wait or 0))
            job.waiting = True
            try:
                while job.state == "running":
                    now = time.monotonic()
                    self._sweep(now)
                    if job.state != "running" or now >= deadline:
                        break
                    self.changed.wait(max(0, min(job.deadline, deadline) - now))
                reply = {"ok": True, "state": job.state, **(job.result or {})}
                if job.state in ("done", "error") and job.ack_deadline is None:
                    job.ack_deadline = time.monotonic() + 30
                return reply
            finally:
                job.waiting = False
                self.changed.notify_all()

    def cancel(self, ident, origin, token, ack=False):
        with self.changed:
            job = self._get(ident, origin, token)
            if ack and job.state not in ("done", "error"):
                raise SPlayerAiError(409, "relay-not-terminal")
            self._discard(ident)
            self.changed.notify_all()
            return {"ok": True, "state": "acknowledged" if ack else "cancelled"}


# ---------------------------------------------------------------------------
# Desktop -> SPlayer AI command coordinator
# ---------------------------------------------------------------------------

class AiCommandCoordinator:
    """One-slot command queue with plugin long-poll, claim tokens and expiry."""

    ACTIONS = ("generate_review", "translate_lyric", "play_song", "play_playlist")

    def __init__(self, clock=None, actions=None):
        self._actions = self.ACTIONS if actions is None else tuple(actions)
        self._clock = clock if clock is not None else (lambda: time.monotonic())
        self._condition = threading.Condition(threading.RLock())
        self._command = None
        self._revision = 0
        self._last_seen = None
        self._running = True
        self._waiters = set()

    def open(self):
        with self._condition:
            self._running = True
            self._condition.notify_all()

    def close(self):
        with self._condition:
            self._running = False
            self._command = None
            self._revision += 1
            self._last_seen = None
            self._waiters.clear()
            self._condition.notify_all()

    @property
    def revision(self) -> int:
        with self._condition:
            return self._revision

    def _expire(self, now):
        command = self._command
        if (
            not command
            or command["status"] not in ("pending", "claimed", "running")
            or now < command["expires_at"]
        ):
            return
        if command["status"] == "claimed" and now < command["pending_until"]:
            command.update(
                status="pending",
                expires_at=command["pending_until"],
                claim_token="",
                origin=None,
            )
        else:
            command.update(status="error", ok=False, message="AI 请求已过期，请重试。")
        self._revision += 1
        self._condition.notify_all()

    def _online(self, now):
        return self._last_seen is not None and now - self._last_seen <= 30

    def _remaining(self, command, now):
        return max(0, int((command["expires_at"] - now) * 1000))

    def status(self):
        with self._condition:
            now = self._clock()
            self._expire(now)
            command = self._command
            public = {
                key: value
                for key, value in (command or {}).items()
                if key not in ("origin", "claim_token", "pending_until", "expires_at")
            }
            if public and command["status"] in ("pending", "claimed", "running"):
                public["remainingMs"] = self._remaining(command, now)
            return {
                "online": self._online(now) if self._running else False,
                "revision": self._revision,
                "command": public or None,
            }

    def request_command(self, action, force_refresh=False, payload=None):
        if action not in self._actions:
            return {"ok": False, "message": "不支持的 AI 请求。"}
        with self._condition:
            now = self._clock()
            self._expire(now)
            if not self._running or not self._online(now):
                return {"ok": False, "message": "AI 插件离线。请确认 SPlayer-Next 与提词器直连已开启。"}
            if self._command and self._command["status"] in ("pending", "claimed", "running"):
                return {"ok": False, "message": "已有 AI 请求正在处理。"}
            ttl = {"play_song": 20, "play_playlist": 45}.get(action, 60)
            self._command = {
                "id": uuid.uuid4().hex,
                "action": action,
                "forceRefresh": bool(force_refresh),
                "payload": dict(payload) if isinstance(payload, dict) else None,
                "status": "pending",
                "created_at": now,
                "expires_at": now + ttl,
                "pending_until": now + ttl,
                "origin": None,
                "claim_token": "",
                "trackTitle": "",
                "track": None,
                "error": "",
                "message": "",
            }
            self._revision += 1
            self._condition.notify_all()
            return {"ok": True, "id": self._command["id"]}

    def poll(self, key=None, wait=0, *, authorized=None, origin=None):
        with self._condition:
            if authorized is not None and not authorized():
                raise SPlayerAiError(401, "bad-token")
            now = self._clock()
            self._last_seen = now
            deadline = now + max(0.0, min(15.0, float(wait or 0)))
            if key in self._waiters or len(self._waiters) >= 4:
                return {"ok": True, "command": None}
            self._waiters.add(key)
            try:
                while True:
                    if not self._running:
                        return {"ok": True, "command": None}
                    if authorized is not None and not authorized():
                        raise SPlayerAiError(401, "bad-token")
                    now = self._clock()
                    self._expire(now)
                    command = self._command
                    if command and command["status"] == "pending":
                        command.update(
                            status="claimed",
                            expires_at=now + 10,
                            origin=origin,
                            claim_token=secrets.token_urlsafe(32),
                        )
                        self._revision += 1
                        delivery = {
                            key: command[key] for key in ("id", "action", "forceRefresh")
                        }
                        if command.get("payload") is not None:
                            delivery["payload"] = command["payload"]
                        self._condition.notify_all()
                        return {"ok": True, "command": dict(delivery, claimToken=command["claim_token"])}
                    if now >= deadline:
                        self._last_seen = now
                        return {"ok": True, "command": None}
                    wake_at = deadline
                    if command and command["status"] == "claimed":
                        wake_at = min(wake_at, command["expires_at"])
                    self._condition.wait(max(0.0, wake_at - now))
            finally:
                self._waiters.discard(key)
                self._condition.notify_all()

    def _matches(self, request_id, action, claim_token, origin=None):
        command = self._command
        return (
            command is not None
            and command["id"] == request_id
            and command["action"] == action
            and isinstance(claim_token, str)
            and len(claim_token) == 43
            and claim_token.isascii()
            and hmac.compare_digest(command["claim_token"], claim_token)
        )

    def report_result(self, payload):
        phase = payload.get("status")
        message = payload.get("message", "")
        title = payload.get("trackTitle", "")
        error_text = payload.get("error", "")
        raw_track = payload.get("track")
        counts = {k: payload[k] for k in ("queuedCount", "totalCount") if k in payload}
        if any(type(value) is not int or not 0 <= value <= 50 for value in counts.values()):
            raise SPlayerAiError(400, "invalid-playback-count")
        if (
            not isinstance(payload.get("id"), str)
            or not re.fullmatch(r"[a-f0-9]{32}", payload["id"])
            or payload.get("action") not in self._actions
            or phase not in ("running", "done", "error")
            or payload.get("ok") is not (phase != "error")
            or not isinstance(message, str)
            or len(message) > 1000
            or not isinstance(title, str)
            or len(title) > 512
            or not isinstance(error_text, str)
            or len(error_text) > 1000
            or any(0xD800 <= ord(char) <= 0xDFFF for char in message + title + error_text)
        ):
            raise SPlayerAiError(400, "invalid-ai-command-result")
        clean_track = None
        if raw_track is not None:
            if not isinstance(raw_track, dict):
                raise SPlayerAiError(400, "invalid-ai-command-result")
            clean_track = {}
            for key, limit in (("title", 256), ("artist", 256), ("source", 64)):
                val = raw_track.get(key, "")
                if (
                    not isinstance(val, str)
                    or len(val) > limit
                    or any(0xD800 <= ord(char) <= 0xDFFF for char in val)
                ):
                    raise SPlayerAiError(400, "invalid-ai-command-result")
                clean_track[key] = val
        with self._condition:
            now = self._clock()
            self._expire(now)
            if not self._matches(payload["id"], payload["action"], payload.get("claimToken")):
                return {"ok": True, "accepted": False}
            command = self._command
            previous = command["status"]
            if previous == "claimed" and phase == "running":
                if command["action"] == "play_playlist":
                    duration = 45.0
                elif command["action"] == "play_song":
                    duration = 20.0
                else:
                    seconds = payload.get("timeoutSec")
                    seconds = seconds if type(seconds) is int and 15 <= seconds <= 600 else 60
                    duration = (
                        max(120.0, seconds + 30.0)
                        if command["action"] == "generate_review"
                        else max(240.0, min(1800.0, seconds * 3.0 + 60.0))
                    )
                command["expires_at"] = now + duration
            if (
                (previous == "claimed" and phase in ("running", "error"))
                or (previous == "running" and phase in ("running", "error", "done"))
                or (previous == "done" and phase == "done")
            ):
                command.update(
                    status=phase,
                    ok=payload["ok"],
                    message=message or command["message"],
                    trackTitle=title or command["trackTitle"],
                )
                command.update(counts)
                if clean_track is not None:
                    command["track"] = clean_track
                if error_text:
                    command["error"] = error_text
                self._revision += 1
                self._condition.notify_all()
                return {
                    "ok": True,
                    "accepted": True,
                    "remainingMs": self._remaining(command, now),
                }
            return {"ok": True, "accepted": False}

    def report(self, *args):
        payload = args[-1] if args else None
        if not isinstance(payload, dict):
            raise SPlayerAiError(400, "invalid-ai-command-result")
        return self.report_result(payload)

    def poll_ai_command(self, client, origin, token, wait):
        return self.poll(client, wait, origin=origin)

    def report_ai_command(self, client, origin, token, payload):
        if not isinstance(payload, dict):
            raise SPlayerAiError(400, "invalid-ai-command-result")
        return self.report_result(payload)

    def wait(self, command_id, timeout=6.0):
        with self._condition:
            deadline = self._clock() + max(0.1, float(timeout))
            while True:
                now = self._clock()
                self._expire(now)
                command = self._command
                if not command or command.get("id") != command_id:
                    return None
                if command["status"] in ("done", "error"):
                    return dict(command)
                remaining = deadline - now
                if remaining <= 0:
                    return dict(command)
                self._condition.wait(min(remaining, 0.25))

    def wait_ai_command(self, command_id, timeout=6.0):
        return self.wait(command_id, timeout)

    def cancel_pending_ai_command(self, command_id):
        with self._condition:
            command = self._command
            if command and command.get("id") == command_id and command.get("status") == "pending":
                command.update(
                    status="error",
                    ok=False,
                    error="timeout",
                    message="SPlayer 播放请求已超时。",
                )
                self._revision += 1
                self._condition.notify_all()

    def check_command_push(self, payload, action, client=None, origin=None, token=None):
        if not isinstance(payload, dict) or payload.get("requestId") is None:
            return
        with self._condition:
            self._expire(self._clock())
            if (
                not self._matches(payload.get("requestId"), action, payload.get("claimToken"), origin)
                or self._command["status"] != "running"
            ):
                raise SPlayerAiError(409, "stale-ai-command")

    def complete_command_push(self, payload, action, origin=None, record_id=None, title="", message=""):
        if not isinstance(payload, dict) or payload.get("requestId") is None:
            return
        with self._condition:
            self._expire(self._clock())
            if (
                self._matches(payload.get("requestId"), action, payload.get("claimToken"), origin)
                and self._command["status"] == "running"
            ):
                self._command.update(
                    status="done",
                    ok=True,
                    recordId=record_id,
                    trackTitle=title,
                    message=message,
                )
                self._revision += 1
                self._condition.notify_all()


# ---------------------------------------------------------------------------
# AI review history store (v2.1.1 compatible ai_reviews.json)
# ---------------------------------------------------------------------------

def _review_text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ""


def _review_time(value, default):
    return value if type(value) is int and 0 < value <= 253402300799999 else default


def _review_content_is_valid(payload):
    return isinstance(payload, dict) and all(
        isinstance(payload.get(key), str)
        and len(payload[key]) <= limit
        and payload[key].strip()
        for key, limit in (("title", 512), ("review", 20000))
    )


class AiReviewStore:
    """Atomic persistent AI review history (max 500 rows)."""

    MAX_ROWS = 500

    def __init__(self, path=None):
        self._path_override = Path(path) if path else None
        self._lock = threading.RLock()
        self._path = None
        self._rows = None
        self._revision = 0
        self._pending_popup_id = None
        self._order = {}

    @property
    def path(self) -> Path:
        if self._path_override is not None:
            return self._path_override
        return get_config_dir() / "ai_reviews.json"

    @property
    def revision(self) -> int:
        with self._lock:
            return self._revision

    @property
    def pending_popup_id(self):
        with self._lock:
            value = self._pending_popup_id
            if value is not None:
                self._pending_popup_id = None
            return value

    @pending_popup_id.setter
    def pending_popup_id(self, value):
        with self._lock:
            self._pending_popup_id = value

    def _load_rows(self, *, reread=False):
        path = self.path
        path_key = str(path)
        with self._lock:
            if not reread and self._rows is not None and self._path == path_key:
                return self._rows
            rows = []
            try:
                if path.is_file():
                    with path.open("r", encoding="utf-8") as fh:
                        saved = json.load(fh)
                    if not isinstance(saved, list):
                        raise ValueError("expected a review list")
                    ids = set()
                    for row in saved:
                        if not _review_content_is_valid(row):
                            raise ValueError("invalid review record")
                        record_id = row.get("id")
                        if (
                            not isinstance(record_id, str)
                            or len(record_id) > 128
                            or not record_id.strip()
                        ):
                            raise ValueError("invalid review ID")
                        record_id = record_id.strip()
                        if record_id in ids:
                            raise ValueError("duplicate review ID")
                        ids.add(record_id)
                        created = _review_time(row.get("created_at"), 0)
                        rows.append(
                            {
                                "id": record_id,
                                "track_key": _review_text(row.get("track_key"), 2048),
                                "title": row["title"].strip(),
                                "artist": _review_text(row.get("artist"), 512),
                                "album": _review_text(row.get("album"), 512),
                                "review": row["review"].strip(),
                                "model": _review_text(row.get("model"), 512),
                                "created_at": created,
                                "updated_at": _review_time(row.get("updated_at"), created),
                            }
                        )
            except FileNotFoundError:
                rows = []
            except (OSError, ValueError, RecursionError) as exc:
                _log.warning("Failed to read AI review history: %s", exc)
                if self._rows is not None:
                    self._revision += 1
                if self._path != path_key:
                    self._pending_popup_id = None
                self._path = path_key
                self._rows = None
                return None
            rows.sort(key=lambda row: row["updated_at"], reverse=True)
            rows = rows[: self.MAX_ROWS]
            if self._path is not None and (self._path != path_key or self._rows != rows):
                self._revision += 1
            if self._path != path_key:
                self._pending_popup_id = None
            self._path = path_key
            self._rows = rows
            return rows

    def _commit(self, rows, popup_id=None, *, path=None):
        target = Path(path) if path is not None else self.path
        try:
            _atomic_write_json(target, rows)
        except Exception as exc:
            _log.warning("Failed to write AI review history: %s", exc)
            return {"ok": False, "reason": "review-storage-failed"}
        pending_id = popup_id or self._pending_popup_id
        self._path = str(target)
        self._rows = rows
        self._revision += 1
        self._pending_popup_id = (
            pending_id if any(row["id"] == pending_id for row in rows) else None
        )
        return {"ok": True, "revision": self._revision, "count": len(rows)}

    def add(self, payload, before_commit=None):
        if not _review_content_is_valid(payload):
            return {"ok": False, "reason": "invalid-review-payload"}
        track_key = _review_text(payload.get("trackKey"), 2048)
        track = payload.get("track")
        source = _review_text(track.get("source"), 64) if isinstance(track, dict) else ""
        if source and track_key.startswith("id:"):
            track_key = ("src:" + source.casefold() + "|" + track_key)[:2048]
        title = payload["title"].strip()
        artist = _review_text(payload.get("artist"), 512)
        producer, sequence = payload.get("reviewProducer"), payload.get("reviewSequence")
        versioned = producer is not None or sequence is not None
        if versioned and (
            not track_key
            or not isinstance(producer, str)
            or not re.fullmatch(r"[a-f0-9]{32}", producer)
            or type(sequence) is not int
            or not 0 < sequence <= 2**53 - 1
        ):
            return {"ok": False, "reason": "invalid-review-payload"}
        with self._lock:
            rows = self._load_rows(reread=True)
            if rows is None:
                return {"ok": False, "reason": "review-store-corrupt"}
            order_key = (str(self.path), track_key, producer)
            if versioned and sequence < self._order.get(order_key, 0):
                return {"ok": False, "reason": "stale-ai-review"}
            if track_key:
                previous = next((row for row in rows if row["track_key"] == track_key), None)
            else:
                pair = (title.casefold(), artist.casefold())
                previous = next(
                    (
                        row
                        for row in rows
                        if (row["title"].casefold(), row["artist"].casefold()) == pair
                    ),
                    None,
                )
            now = int(time.time() * 1000)
            record = {
                "id": previous["id"] if previous else uuid.uuid4().hex,
                "track_key": track_key or (previous["track_key"] if previous else ""),
                "title": title,
                "artist": artist,
                "album": _review_text(payload.get("album"), 512),
                "review": payload["review"].strip(),
                "model": _review_text(payload.get("model"), 512),
                "created_at": previous["created_at"] if previous else _review_time(payload.get("createdAt"), now),
                "updated_at": max(now, rows[0]["updated_at"]) if rows else now,
            }
            top = [record] + [row for row in rows if row is not previous]
            if before_commit is not None:
                before_commit()
            result = self._commit(
                top[: self.MAX_ROWS],
                record["id"] if payload.get("autoShow", True) is True else None,
            )
            if result["ok"] and versioned:
                self._order.pop(order_key, None)
                self._order[order_key] = sequence
                if len(self._order) > 500:
                    del self._order[next(iter(self._order))]
            if result["ok"]:
                result["record"] = dict(record)
            return result

    def list(self, query=""):
        term = str(query or "").strip().casefold()
        with self._lock:
            rows = self._load_rows()
            if rows is None:
                return []
            return [
                dict(row)
                for row in rows
                if not term
                or any(term in row[key].casefold() for key in ("title", "artist", "album", "review"))
            ]

    def delete(self, review_id):
        with self._lock:
            rows = self._load_rows(reread=True)
            if rows is None:
                return {"ok": False, "reason": "review-store-corrupt"}
            retained = [row for row in rows if row["id"] != review_id]
            if len(retained) == len(rows):
                return {"ok": False, "reason": "review-not-found"}
            return self._commit(retained)

    def clear(self):
        with self._lock:
            return self._commit([], path=self.path)


# ---------------------------------------------------------------------------
# AMLL TTML export helpers
# ---------------------------------------------------------------------------

_TTML_XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_FILENAME_BAD_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAMES = frozenset(
    (
        "con",
        "prn",
        "aux",
        "nul",
        "com1",
        "com2",
        "com3",
        "com4",
        "com5",
        "com6",
        "com7",
        "com8",
        "com9",
        "lpt1",
        "lpt2",
        "lpt3",
        "lpt4",
        "lpt5",
        "lpt6",
        "lpt7",
        "lpt8",
        "lpt9",
    )
)


def _ttml_text(value):
    return _TTML_XML_BAD.sub("", value) if isinstance(value, str) else ""


def _ttml_time(value, default=None):
    if type(value) in (int, float) and 0 <= value <= 2**53 - 1:
        return int(round(value))
    return default


def _ttml_stamp(value):
    minutes, remainder = divmod(value, 60000)
    seconds, millis = divmod(remainder, 1000)
    return "%02d:%02d.%03d" % (minutes, seconds, millis)


def _ttml_platform_id(track):
    if not isinstance(track, dict):
        return "", ""
    source = str(track.get("source") or "").strip().lower()
    platform = {
        "netease": "ncmMusicId",
        "ncm": "ncmMusicId",
        "qqmusic": "qqMusicId",
        "qq": "qqMusicId",
    }
    name = platform.get(source, "")
    for value in (track.get("extId"), track.get("id")):
        if type(value) not in (str, int):
            continue
        value = str(value).strip()
        prefixed = re.fullmatch(
            r"(netease|ncm|qqmusic|qq)[:_.-]([A-Za-z0-9_-]{1,64})", value, re.I
        )
        if prefixed:
            detected = platform[prefixed[1].lower()]
            if name and name != detected:
                continue
            name = detected
            value = prefixed[2]
        if name == "ncmMusicId" and re.fullmatch(r"[0-9]{1,40}", value):
            return name, value
        if name == "qqMusicId" and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
            return name, value
    value = str(track.get("id") or "").strip()
    return "", value if re.fullmatch(r"[0-9]{1,40}", value) else ""


def _ttml_track_info(track):
    if not isinstance(track, dict):
        return "", "", ""
    title = _ttml_text(track.get("title")).strip() or _ttml_text(track.get("name")).strip()
    artists = track.get("artists")
    names = []
    if isinstance(artists, list):
        for row in artists:
            name = _ttml_text(row.get("name") if isinstance(row, dict) else row).strip()
            if name:
                names.append(name)
    artist = " / ".join(names) or _ttml_text(track.get("artist")).strip()
    album = track.get("album")
    album = _ttml_text(album.get("name") if isinstance(album, dict) else album).strip()
    return title, artist, album


def _ttml_language(value):
    candidate = str(value or "").strip()
    aliases = {
        "简体中文": "zh-CN",
        "简中": "zh-CN",
        "中文": "zh-CN",
        "中文简体": "zh-CN",
        "简体": "zh-CN",
        "繁體中文": "zh-TW",
        "繁体中文": "zh-TW",
        "英语": "en",
        "日语": "ja",
        "韩语": "ko",
    }
    return aliases.get(
        candidate,
        candidate if re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", candidate) else "zh-CN",
    )


def _ttml_rows(lines):
    rows = []
    for line in lines if isinstance(lines, list) else ():
        if not isinstance(line, dict):
            continue
        words = []
        for word in line.get("words") if isinstance(line.get("words"), list) else ():
            if not isinstance(word, dict):
                continue
            label = _ttml_text(
                word.get("word") if isinstance(word.get("word"), str) else word.get("text")
            )
            if label:
                words.append(
                    (
                        label,
                        _ttml_time(word.get("startTime")),
                        _ttml_time(word.get("endTime")),
                    )
                )
        word_text = "".join(label for label, _, _ in words)
        text = _ttml_text(line.get("text"))
        timed = bool(
            word_text.strip()
            and any(
                start is not None and end is not None and end >= start
                for _, start, end in words
            )
        )
        if not text.strip() and not word_text.strip():
            continue
        start = _ttml_time(line.get("startTime"))
        if start is None:
            start = min((begin for _, begin, _ in words if begin is not None), default=0)
        rows.append(
            {
                "start": start,
                "end": _ttml_time(line.get("endTime")),
                "text": word_text if timed else (text if text.strip() else word_text),
                "words": words if timed else [],
                "duet": line.get("isDuet") is True,
                "bg": line.get("isBG") is True,
                "translation": _ttml_text(line.get("translatedLyric")).strip(),
                "roman": _ttml_text(line.get("romanLyric")).strip(),
            }
        )
    rows.sort(key=lambda row: (row["start"], row["bg"]))
    next_start = following = None
    for row in reversed(rows):
        start = row["start"]
        if following != start:
            next_start = following
        if not row["bg"]:
            following = start
        if row["end"] is None:
            row["end"] = next_start if next_start is not None else start + 3000
        word_end = max(
            (
                end
                for _, begin, end in row["words"]
                if begin is not None and end is not None and end >= begin
            ),
            default=start,
        )
        row["end"] = max(start, row["end"], word_end)
    return rows


def _ttml_write_row(element, row, lang):
    if row["words"]:
        cursor, end = row["start"], row["end"]
        for label, start, finish in row["words"]:
            start = min(end, max(cursor, start if start is not None else cursor))
            finish = min(end, max(start, finish if finish is not None else start))
            ET.SubElement(
                element,
                "span",
                {"begin": _ttml_stamp(start), "end": _ttml_stamp(finish)},
            ).text = label
            cursor = start
    else:
        element.text = row["text"]
    if row["translation"]:
        ET.SubElement(
            element,
            "span",
            {"ttm:role": "x-translation", "xml:lang": lang},
        ).text = row["translation"]
    if row["roman"]:
        ET.SubElement(element, "span", {"ttm:role": "x-roman"}).text = row["roman"]


def _render_export_ttml(track, lines, target_lang):
    track = track if isinstance(track, dict) else {}
    rows = _ttml_rows(lines)
    if not rows:
        raise ValueError("empty original lyrics")
    word_timed = any(row["words"] for row in rows)
    root = ET.Element(
        "tt",
        {
            "xmlns": "http://www.w3.org/ns/ttml",
            "xmlns:ttm": "http://www.w3.org/ns/ttml#metadata",
            "xmlns:amll": "http://www.example.com/ns/amll",
            "xmlns:itunes": "http://music.apple.com/lyric-ttml-internal",
            "itunes:timing": "Word" if word_timed else "Line",
        },
    )
    head = ET.SubElement(ET.SubElement(root, "head"), "metadata")
    for ident, type_ in (("v1", "person"), ("v2", "other")):
        ET.SubElement(head, "ttm:agent", {"type": type_, "xml:id": ident})
    title, artist, album = _ttml_track_info(track)
    platform, ident = _ttml_platform_id(track)
    for key, value in (
        ("musicName", title),
        ("artists", artist),
        ("album", album),
        (platform, ident),
        ("limbusAiLyric", "1"),
    ):
        if key and value:
            ET.SubElement(head, "amll:meta", {"key": key, "value": value})
    duration = _ttml_stamp(
        max(
            _ttml_time(track.get("duration"), 0),
            max(row["end"] for row in rows),
        )
    )
    body = ET.SubElement(root, "body", {"dur": duration})
    group = ET.SubElement(body, "div", {"begin": "00:00.000", "end": duration})
    lang = _ttml_language(target_lang)
    main_line, main_end, group_end = None, None, None
    for row in rows:
        bounds = {
            "begin": _ttml_stamp(row["start"]),
            "end": _ttml_stamp(row["end"]),
        }
        if row["bg"] and main_line is not None and row["start"] <= main_end:
            bounds["ttm:role"] = "x-bg"
            line = ET.SubElement(main_line, "span", bounds)
            group_end = max(group_end, row["end"])
            main_line.set("end", _ttml_stamp(group_end))
        else:
            bounds.update(
                {
                    "ttm:agent": "v2" if row["duet"] else "v1",
                    "itunes:key": "L%d" % (len(group) + 1),
                }
            )
            line = ET.SubElement(group, "p", bounds)
            if not row["bg"]:
                main_line, main_end, group_end = line, row["end"], row["end"]
        _ttml_write_row(line, row, lang)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        + ET.tostring(root, encoding="unicode"),
        rows,
        word_timed,
    )


def build_export_ttml(track, lines, target_lang="zh-CN"):
    """Build AMLL TTML with original text, word timing and translations."""
    return _render_export_ttml(track, lines, target_lang)[0]


# ---------------------------------------------------------------------------
# AI bilingual lyric (TTML) store
# ---------------------------------------------------------------------------

def _plugin_track_key(track):
    if not isinstance(track, dict):
        return ""
    ident = str(track.get("id") or "").strip()
    if ident:
        return "id:" + ident
    for name in ("path", "filePath", "file_path", "localPath"):
        value = track.get(name)
        if isinstance(value, str) and value.strip():
            return "path:" + value.strip().replace("\\", "/")
    return ""


def _ai_lyric_track(payload):
    track = payload.get("track")
    if not isinstance(track, dict):
        raise ValueError("invalid track")
    title, artist, album = _ttml_track_info(track)
    if not title:
        raise ValueError("missing track title")
    result = {
        name: track[name]
        for name in (
            "id",
            "extId",
            "source",
            "duration",
            "path",
            "filePath",
            "file_path",
            "localPath",
        )
        if type(track.get(name)) in (str, int, float)
    }
    result.update(title=title, artist=artist, album=album)
    return result


def _safe_stem(record):
    title = _FILENAME_BAD_RE.sub("_", str((record or {}).get("title") or ""))
    title = re.sub(r"\s+", " ", title).strip().strip(".")
    if len(title) > 80:
        title = title[:80].rstrip(" .")
    if not title:
        title = "SPlayer-Lyric"
    if title.lower() in _RESERVED_NAMES:
        title = "_" + title
    safe_id = re.sub(r"[^0-9A-Za-z_-]+", "", str((record or {}).get("track_id") or ""))
    safe_id = safe_id[:40]
    return "%s.%s" % (title, safe_id) if safe_id else title


def _ai_lyric_has_marker(xml):
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError("invalid lyric file") from exc
    return (
        root.tag == "{http://www.w3.org/ns/ttml}tt"
        and root.find(
            "./tt:head/tt:metadata/amll:meta[@key='limbusAiLyric'][@value='1']",
            {
                "tt": "http://www.w3.org/ns/ttml",
                "amll": "http://www.example.com/ns/amll",
            },
        )
        is not None
    )


def _ai_lyric_file_hash(path):
    import stat

    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise ValueError("unsafe lyric file")
    with open(path, "rb") as source:
        digest = hashlib.sha256()
        for block in iter(lambda: source.read(65536), b""):
            digest.update(block)
        return digest.hexdigest()


class AiLyricStore:
    """Atomic AI TTML lyric writer and index (v2.1.1 compatible)."""

    MAX_ROWS = 300

    def __init__(self, path=None, staging_dir=None):
        self._path_override = Path(path) if path else None
        self._staging_override = Path(staging_dir) if staging_dir else None
        self._lock = threading.RLock()
        self._path = None
        self._rows = None
        self._revision = 0
        self._status = None

    @property
    def path(self) -> Path:
        if self._path_override is not None:
            return self._path_override
        return get_config_dir() / "ai_lyrics_index.json"

    @property
    def index_path(self) -> Path:
        return self.path

    @property
    def staging_dir(self) -> Path:
        if self._staging_override is not None:
            return self._staging_override
        return get_config_dir() / "splayer_lyrics"

    @property
    def revision(self) -> int:
        with self._lock:
            return self._revision

    @staticmethod
    def build_export_ttml(track, lines, target_lang="zh-CN"):
        return build_export_ttml(track, lines, target_lang)

    def local_lyric_status(self):
        status = local_lyric_status()
        if self._staging_override is not None:
            status["staging_dir"] = str(self._staging_override)
            status["ready"] = bool(status["enabled"] and status["writable_dir"])
        return status

    @staticmethod
    def _public_record(row):
        return {
            key: copy.deepcopy(value)
            for key, value in row.items()
            if key not in ("ttml_z", "track", "hash")
        }

    def _load_index(self, *, reread=False):
        path = self.path
        path_key = str(path)
        with self._lock:
            if not reread and self._rows is not None and self._path == path_key:
                return self._rows
            rows = []
            try:
                if path.is_file():
                    with path.open("r", encoding="utf-8") as source:
                        data = json.load(source)
                    if not isinstance(data, list) or any(
                        not isinstance(row, dict)
                        or not isinstance(row.get("id"), str)
                        or not row["id"]
                        or not isinstance(row.get("path"), str)
                        or not os.path.isabs(row["path"])
                        or os.path.splitext(row["path"])[1].lower() != ".ttml"
                        or not isinstance(row.get("track"), dict)
                        or not isinstance(row.get("preview"), list)
                        or not isinstance(row.get("ttml_z"), str)
                        or not isinstance(row.get("hash"), str)
                        or not re.fullmatch(r"[0-9a-f]{64}", row["hash"])
                        for row in data
                    ) or len({row["id"] for row in data}) != len(data):
                        raise ValueError("invalid AI lyric index")
                    rows = [dict(row) for row in data]
            except FileNotFoundError:
                rows = []
            except (OSError, ValueError, RecursionError) as exc:
                _log.warning("Failed to read AI lyric index: %s", exc)
                if self._rows is not None:
                    self._revision += 1
                self._path = path_key
                self._rows = None
                return None
            rows = rows[: self.MAX_ROWS]
            changed = self._rows != rows or self._path != path_key
            if changed:
                self._revision += 1
            self._path = path_key
            self._rows = rows
            return rows

    def _commit(self, rows):
        target = self.path
        _atomic_write_json(target, rows)
        self._path = str(target)
        self._rows = [dict(row) for row in rows]
        self._revision += 1
        return self._revision

    def _target(self, track, status):
        repo = (
            next((path for path in status["repo_dirs"] if _dir_writable(path)), "")
            if status["enabled"]
            else ""
        )
        directory, mode = (repo, "repo") if repo else (status["staging_dir"], "staging")
        _, ident = _ttml_platform_id(track)
        stem = _safe_stem({"title": track["title"], "track_id": ident})
        return os.path.join(os.path.realpath(directory), stem + ".ttml"), mode

    def _managed_path(self, path, status):
        if (
            not isinstance(path, str)
            or not os.path.isabs(path)
            or os.path.splitext(path)[1].lower() != ".ttml"
            or os.path.islink(path)
        ):
            raise ValueError("unsafe lyric file")
        resolved = os.path.realpath(path)
        candidate = os.path.normcase(resolved)
        if os.path.splitext(candidate)[1].lower() == ".ttml":
            for directory in (*status.get("repo_dirs", []), status.get("staging_dir", "")):
                if not directory:
                    continue
                root = os.path.normcase(os.path.realpath(directory))
                try:
                    if candidate != root and os.path.commonpath((candidate, root)) == root:
                        return resolved
                except ValueError:
                    continue
        raise ValueError("lyric file is outside managed directories")

    def _remove_file(self, row, status):
        import stat

        path = self._managed_path(row["path"], status)
        try:
            if not stat.S_ISREG(os.lstat(path).st_mode):
                raise ValueError("unsafe lyric file")
            with open(path, "rb") as source:
                xml = source.read(8 * 1024 * 1024 + 1)
            if len(xml) > 8 * 1024 * 1024 or hashlib.sha256(xml).hexdigest() != row["hash"]:
                raise ValueError("lyric file has changed")
            if not _ai_lyric_has_marker(xml):
                raise ValueError("lyric file has no ownership marker")
        except FileNotFoundError:
            return None
        moved = path + "." + uuid.uuid4().hex + ".tmp"
        os.replace(path, moved)
        return path, moved

    def _write_ai_lyric(self, rows, previous, record, ttml, overwrite, *, before_commit=None):
        status = self.local_lyric_status()
        with self._lock:
            self._status = status
        path, mode = self._target(record["track"], status)
        digest = hashlib.sha256(ttml.encode("utf-8")).hexdigest()
        canonical = os.path.normcase
        occupied = {canonical(row["path"]) for row in rows if row is not previous}
        directory, name = os.path.split(path)
        identity = json.dumps([record["track"].get("source"), record["track_key"]])
        marker = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
        candidates = [path, os.path.join(directory, marker + "." + name)]
        if previous and canonical(os.path.dirname(previous["path"])) == canonical(directory):
            old_name = os.path.basename(previous["path"])
            if re.fullmatch(
                re.escape(marker) + r"\.[0-9a-f]{12}\." + re.escape(name), old_name
            ):
                candidates.insert(0, previous["path"])
        candidates.append(
            os.path.join(directory, marker + "." + uuid.uuid4().hex[:12] + "." + name)
        )
        on_disk = None
        for candidate in candidates:
            if canonical(candidate) in occupied:
                continue
            try:
                path = self._managed_path(candidate, status)
                on_disk = _ai_lyric_file_hash(path)
            except FileNotFoundError:
                on_disk = None
                break
            except ValueError:
                continue
            if not overwrite and on_disk != digest:
                return {"ok": False, "reason": "exists", "path": path}
            if (
                not previous
                or canonical(previous["path"]) != canonical(path)
                or previous["hash"] != on_disk
            ):
                continue
            with open(path, "rb") as stream:
                old_xml = stream.read(8 * 1024 * 1024 + 1)
            if len(old_xml) <= 8 * 1024 * 1024 and _ai_lyric_has_marker(old_xml):
                break
        else:
            return {"ok": False, "reason": "lyric-path-conflict"}
        if before_commit is not None:
            before_commit()
        result = {
            "ok": True,
            "path": path,
            "dir": os.path.dirname(path),
            "mode": mode,
            "repo_enabled": status["enabled"],
            "format": "ttml",
            "word_timed": record["word_timed"],
            "translated_lines": record["translated_lines"],
            "ttml": ttml,
        }
        if (
            previous
            and all(previous.get(key) == record.get(key) for key in ("track", "target_lang"))
            and previous["path"] == path
            and previous.get("mode") == mode
            and previous["hash"] == on_disk == digest
        ):
            return dict(
                result,
                record=self._public_record(previous),
                revision=self._revision,
            )
        if on_disk is not None and on_disk != digest and not overwrite:
            return {"ok": False, "reason": "exists", "path": path}

        backup = None
        written = False
        try:
            if on_disk != digest:
                if on_disk is not None:
                    backup = path + "." + uuid.uuid4().hex + ".tmp"
                    shutil.copyfile(path, backup)
                    if _ai_lyric_file_hash(backup) != on_disk or _ai_lyric_file_hash(path) != on_disk:
                        return {"ok": False, "reason": "lyric-path-conflict"}
                _write_text_atomic(path, ttml, create_only=on_disk is None)
                written = True
            record = dict(
                record,
                path=path,
                mode=mode,
                hash=digest,
                updated_at=int(time.time() * 1000),
            )
            revision = self._commit(
                ([record] + [row for row in rows if row is not previous])[: self.MAX_ROWS]
            )
        except Exception:
            if written and _ai_lyric_file_hash(path) == digest:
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
        if previous and os.path.normcase(previous["path"]) != os.path.normcase(path):
            try:
                old = self._remove_file(previous, status)
                if old:
                    os.unlink(old[1])
            except (OSError, ValueError) as exc:
                _log.warning("Failed to remove old AI lyric: %s", exc)
        return dict(
            result,
            record=self._public_record(record),
            revision=revision,
        )

    def save(self, payload, overwrite=True, before_commit=None):
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("lines"), list)
            or not payload["lines"]
        ):
            return {"ok": False, "reason": "invalid-lyric-payload"}
        try:
            track = _ai_lyric_track(payload)
            lang = _ttml_language(payload.get("targetLang") or payload.get("target_lang"))
            ttml, rows, word_timed = _render_export_ttml(track, payload["lines"], lang)
        except (ValueError, TypeError, RecursionError):
            return {"ok": False, "reason": "invalid-lyric-payload"}
        key = _plugin_track_key(track) or (
            "title:" + track["title"].casefold() + "\n" + track["artist"].casefold()
        )
        with self._lock:
            saved = self._load_index(reread=True)
            if saved is None:
                return {"ok": False, "reason": "lyric-index-corrupt"}
            previous = next(
                (
                    row
                    for row in saved
                    if row.get("track_key") == key
                    and row.get("track", {}).get("source") == track.get("source")
                ),
                None,
            )
            record = {
                "id": previous["id"] if previous else uuid.uuid4().hex,
                "track_key": key,
                "track": track,
                "target_lang": lang,
                "title": track["title"],
                "artist": track["artist"],
                "format": "ttml",
                "word_timed": word_timed,
                "translated_lines": sum(1 for row in rows if row["translation"]),
                "preview": [[row["start"], row["text"], row["translation"]] for row in rows],
                "ttml_z": base64.b64encode(zlib.compress(ttml.encode("utf-8"))).decode("ascii"),
            }
            try:
                result = self._write_ai_lyric(
                    saved, previous, record, ttml, overwrite, before_commit=before_commit
                )
            except (OSError, ValueError) as exc:
                _log.warning("Failed to write AI TTML lyric: %s", exc)
                return {"ok": False, "reason": "lyric-write-failed"}
        return result

    def rewrite(self, lyric_id):
        with self._lock:
            rows = self._load_index(reread=True)
            if rows is None:
                return {"ok": False, "reason": "lyric-index-corrupt"}
            record = next((row for row in rows if row["id"] == lyric_id), None)
            if record is None:
                return {"ok": False, "reason": "lyric-not-found"}
            try:
                decoder = zlib.decompressobj()
                xml = decoder.decompress(
                    base64.b64decode(record["ttml_z"], validate=True), 8 * 1024 * 1024
                )
                if (
                    not decoder.eof
                    or decoder.unused_data
                    or hashlib.sha256(xml).hexdigest() != record["hash"]
                ):
                    raise ValueError("invalid stored TTML")
                updated = record
                if not _ai_lyric_has_marker(xml):
                    xml = xml.replace(
                        b"</metadata>",
                        b'<amll:meta key="limbusAiLyric" value="1" /></metadata>',
                        1,
                    )
                    if not _ai_lyric_has_marker(xml):
                        raise ValueError("invalid legacy TTML metadata")
                    updated = dict(
                        record,
                        ttml_z=base64.b64encode(zlib.compress(xml)).decode("ascii"),
                    )
                return self._write_ai_lyric(rows, record, updated, xml.decode("utf-8"), True)
            except (OSError, ValueError, zlib.error, binascii.Error, UnicodeError) as exc:
                _log.warning("Failed to rewrite AI TTML lyric: %s", exc)
                return {"ok": False, "reason": "lyric-write-failed"}

    def delete(self, lyric_id):
        with self._lock:
            rows = self._load_index(reread=True)
            if rows is None:
                return {"ok": False, "reason": "lyric-index-corrupt"}
            record = next((row for row in rows if row["id"] == lyric_id), None)
            if record is None:
                return {"ok": False, "reason": "lyric-not-found"}
            try:
                moved = self._remove_file(record, self.local_lyric_status())
                try:
                    revision = self._commit([row for row in rows if row is not record])
                except Exception:
                    if moved:
                        try:
                            os.replace(moved[1], moved[0])
                        except OSError:
                            pass
                    raise
            except (OSError, ValueError) as exc:
                _log.warning("Failed to delete AI TTML lyric: %s", exc)
                return {"ok": False, "reason": "lyric-delete-failed"}
            if moved:
                try:
                    os.unlink(moved[1])
                except OSError as exc:
                    _log.warning("Failed to clean AI TTML temp file: %s", exc)
            return {"ok": True, "revision": revision}

    def list(self, query=""):
        term = str(query or "").strip().casefold()
        with self._lock:
            rows = self._load_index()
            if rows is None:
                return []
            return [
                self._public_record(row)
                for row in rows
                if not term
                or term in str(row.get("title") or "").casefold()
                or term in str(row.get("artist") or "").casefold()
            ]


__all__ = [
    "AiCommandCoordinator",
    "AiLyricStore",
    "AiReviewStore",
    "SPlayerAiError",
    "SPlayerAiRelay",
    "build_export_ttml",
    "local_lyric_status",
]
