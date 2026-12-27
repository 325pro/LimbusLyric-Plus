"""Per-configuration desktop instance lock and local activation channel."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEventLoop, QLockFile, QObject, QSysInfo, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .config import get_config_dir
from .logging_util import get_logger

_MAX_REQUEST = 4096
_ACK = b"OK\n"


class SingleInstanceGuard(QObject):
    """The file lock owns the instance. IPC failure never authorizes a second one."""

    activate_requested = Signal(dict)

    def __init__(self, config_dir: Path | str | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        directory = (Path(config_dir) if config_dir is not None else get_config_dir()).resolve()
        directory.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(os.fsencode(os.path.normcase(str(directory)))).hexdigest()[:16]
        self._server_name = f"wuxian-lyric-v3-{key}"
        self._lock = QLockFile(str(directory / ".wuxian-lyric.instance.lock"))
        self._lock.setStaleLockTime(0)
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._accept_connections)

    def acquire_or_notify(
        self,
        *,
        payload: dict[str, Any] | None = None,
        retry_ms: int | None = None,
        connect_timeout_ms: int = 600,
    ) -> bool:
        if self._lock.isLocked():
            return True
        if retry_ms is None:
            retry_ms = 5000 if os.environ.get("WUXIAN_WAIT_PREVIOUS_INSTANCE") == "1" else 1200
        deadline = time.monotonic() + max(0, retry_ms) / 1000
        request = json.dumps(
            payload if payload is not None else {"action": "activate", "minimized": False},
            ensure_ascii=False, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8") + b"\n"
        if len(request) > _MAX_REQUEST:
            raise ValueError("Activation request exceeds 4096 bytes")

        sent = False
        while not self._lock.tryLock(0):
            if self._lock.error() != QLockFile.LockError.LockFailedError:
                get_logger().warning("Cannot acquire instance lock: %s", self._lock.error())
                return False
            # Once a request has been written, a slow primary may still process it.
            # Keep trying the lock during handover without queuing duplicate activations.
            if not sent:
                remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
                sent, acknowledged = self._notify(request, max(1, min(connect_timeout_ms, remaining_ms)))
                if acknowledged:
                    return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if not self._lock.tryLock(0) and not self._recover_dead_owner():
                    get_logger().warning("Instance lock still held, activation was not acknowledged")
                    return False
                break
            time.sleep(min(0.1, remaining))

        # Only the owner may remove a stale Unix socket.
        QLocalServer.removeServer(self._server_name)
        if not self._server.listen(self._server_name):
            get_logger().warning("Instance lock acquired, activation IPC unavailable: %s", self._server.errorString())
        return True

    def _recover_dead_owner(self) -> bool:
        # tryLock already performs Qt's native PID/host checks on both platforms.
        # Only force cleanup with positive proof of a dead local PID. Never use
        # os.kill(pid, 0) on Windows, where it can terminate the other process.
        if os.name != "posix":
            return False
        info = self._lock.getLockInfo()
        if not info:
            return False
        pid, host, _ = info
        if not host or host != QSysInfo.machineHostName() or pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            if self._lock.getLockInfo() == info:
                self._lock.removeStaleLockFile()
            return self._lock.tryLock(0)
        except (OSError, OverflowError):
            pass
        return False

    def _notify(self, request: bytes, timeout_ms: int) -> tuple[bool, bool]:
        """Return (request written, OK received) within one bounded attempt."""
        socket = QLocalSocket()
        socket.setReadBufferSize(len(_ACK))
        deadline = time.monotonic() + timeout_ms / 1000
        try:
            socket.connectToServer(self._server_name)
            if not socket.waitForConnected(timeout_ms):
                return False, False
            if socket.write(request) != len(request):
                return False, False
            socket.flush()
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            socket.readyRead.connect(loop.quit)
            socket.disconnected.connect(loop.quit)
            timer.start(max(1, int((deadline - time.monotonic()) * 1000)))
            while (
                socket.bytesAvailable() < len(_ACK)
                and socket.state() == QLocalSocket.LocalSocketState.ConnectedState
                and timer.isActive()
            ):
                loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
            return True, bytes(socket.read(len(_ACK))) == _ACK
        finally:
            socket.abort()

    def _accept_connections(self) -> None:
        while self._server.hasPendingConnections():
            peer = self._server.nextPendingConnection()
            if peer is None:
                break
            peer.setReadBufferSize(_MAX_REQUEST)
            peer.disconnected.connect(peer.deleteLater)
            timeout = QTimer(peer)
            timeout.setSingleShot(True)
            timeout.timeout.connect(peer.abort)
            timeout.start(1500)
            peer.readyRead.connect(self._read_request)
            self._consume(peer)

    def _read_request(self) -> None:
        peer = self.sender()
        if isinstance(peer, QLocalSocket):
            self._consume(peer)

    def _consume(self, peer: QLocalSocket) -> None:
        if not peer.canReadLine():
            if peer.bytesAvailable() >= _MAX_REQUEST:
                peer.abort()
            return
        peer.readyRead.disconnect(self._read_request)
        try:
            raw = bytes(peer.read(_MAX_REQUEST))
            if not raw.endswith(b"\n") or b"\n" in raw[:-1]:
                raise ValueError("Expected one JSON line")
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict) or payload.get("action", "activate") != "activate":
                raise ValueError("Invalid activation request")
            if any(type(payload[k]) is not bool for k in ("minimized", "demo") if k in payload):
                raise ValueError("Invalid activation flag")
        except (ValueError, RecursionError):
            peer.abort()
            return
        peer.write(_ACK)
        peer.disconnectFromServer()
        self.activate_requested.emit(payload)

    def release(self) -> None:
        if not self._lock.isLocked():
            return
        try:
            self._server.close()
            for peer in self._server.findChildren(QLocalSocket):
                peer.abort()
        finally:
            self._lock.unlock()
