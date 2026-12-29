"""One-use Ed25519 challenges. SSHSIG v1 follows OpenSSH PROTOCOL.sshsig."""
import base64
import hashlib
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


NAMESPACE = "wuxian-admin"
ALGORITHM = b"ssh-ed25519"
TTL = 120


def _decode(value):
    if not isinstance(value, str) or not value.isascii() or len(value) > 8192:
        raise ValueError("签名格式错误")
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


def _string(value):
    return len(value).to_bytes(4, "big") + value


class _Reader:
    def __init__(self, raw):
        self.raw = raw

    def take(self, n):
        if n > len(self.raw):
            raise ValueError("SSH 数据不完整")
        value, self.raw = self.raw[:n], self.raw[n:]
        return value

    def string(self):
        return self.take(int.from_bytes(self.take(4), "big"))

    def finish(self):
        if self.raw:
            raise ValueError("SSH 数据含多余内容")


def _ed_blob(blob, size):
    reader = _Reader(blob)
    kind, raw = reader.string(), reader.string()
    reader.finish()
    if kind != ALGORITHM or len(raw) != size:
        raise ValueError("仅支持 Ed25519")
    return raw


# Options are one field, except for spaces inside quoted values. Never match
# an apparent key buried in a command, a comment, or a different key type.
_KEY_LINE = re.compile(
    r'^(?:(?:[^\s"]|"(?:[^"\\]|\\.)*")+\s+)?ssh-ed25519\s+(\S+)(?:\s+(.*))?$'
)


def load_authorized_keys(path=None):
    path = Path(path or os.environ.get("ADMIN_AUTHORIZED_KEYS") or "/root/.ssh/authorized_keys")
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except FileNotFoundError:
        return {}
    keys = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = _KEY_LINE.fullmatch(line)
        if not match:
            continue
        try:
            blob = _decode(match[1])
            raw = _ed_blob(blob, 32)
        except ValueError:
            continue
        fp = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
        keys[raw] = dict(key_label=(match[2] or fp).strip()[:160], key_fp=fp)
    return keys


def _sshsig(armor, message):
    if not isinstance(armor, str) or len(armor) > 8192:
        raise ValueError("SSHSIG 格式错误")
    lines = armor.strip().splitlines()
    if len(lines) < 3 or lines[0] != "-----BEGIN SSH SIGNATURE-----" or lines[-1] != "-----END SSH SIGNATURE-----":
        raise ValueError("请粘贴完整的 SSH 签名")
    reader = _Reader(_decode("".join(lines[1:-1])))
    if reader.take(10) != b"SSHSIG\x00\x00\x00\x01":
        raise ValueError("SSHSIG 版本错误")
    key = _ed_blob(reader.string(), 32)
    namespace, reserved, algorithm = reader.string(), reader.string(), reader.string()
    sig = _ed_blob(reader.string(), 64)
    reader.finish()
    if namespace != NAMESPACE.encode() or reserved or algorithm not in (b"sha256", b"sha512"):
        raise ValueError("SSHSIG 参数错误")
    hashed = hashlib.new(algorithm.decode(), message).digest()
    signed = b"SSHSIG" + b"".join(map(_string, (namespace, reserved, algorithm, hashed)))
    return key, sig, signed


class AdminAuthManager:
    def __init__(self, authorized_keys_path=None):
        self.keys = load_authorized_keys(authorized_keys_path)
        self.fingerprints = [v["key_fp"] for v in self.keys.values()]
        self._pending = OrderedDict()
        self._lock = threading.Lock()

    def issue_challenge(self, ip, now=None):
        now = int(time.time() if now is None else now)
        cid = secrets.token_hex(16)
        challenge = f"{NAMESPACE}:{cid}:{now}:{secrets.token_hex(32)}"
        with self._lock:
            while self._pending and (len(self._pending) >= 200 or next(iter(self._pending.values()))[0] <= now):
                self._pending.popitem(last=False)
            self._pending[cid] = (now + TTL, challenge, ip)
        return dict(challenge_id=cid, challenge=challenge, expires_in=TTL, namespace=NAMESPACE,
                    key_count=len(self.keys), fingerprints=self.fingerprints[:])

    def verify_signature(self, challenge_id, signature_b64="", sshsig_armor="", now=None):
        now = time.time() if now is None else now
        with self._lock:
            pending = self._pending.pop(challenge_id, None) if isinstance(challenge_id, str) else None
        if not pending or pending[0] <= now:
            raise ValueError("挑战已过期或已使用")
        message = pending[1].encode("utf-8")
        if bool(sshsig_armor) == bool(signature_b64):
            raise ValueError("请选择一种签名格式")
        if sshsig_armor:
            key, sig, message = _sshsig(sshsig_armor, message)
            candidates = [key] if key in self.keys else []
        else:
            sig = _decode(signature_b64)
            candidates = self.keys if len(sig) == 64 else []
        for raw in candidates:
            try:
                Ed25519PublicKey.from_public_bytes(raw).verify(sig, message)
                return self.keys[raw].copy()
            except InvalidSignature:
                continue
        raise ValueError("未通过公钥验证")
