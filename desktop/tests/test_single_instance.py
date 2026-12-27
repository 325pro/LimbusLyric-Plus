"""Single-instance lock and real Qt local socket activation."""

from pathlib import Path

from PySide6.QtCore import QLockFile

from wuxian_lyric.app import parse_args
from wuxian_lyric.single_instance import SingleInstanceGuard


def test_notify_primary_and_reacquire(qapp, tmp_path: Path) -> None:
    first = SingleInstanceGuard(tmp_path)
    second = SingleInstanceGuard(tmp_path)
    received = []
    first.activate_requested.connect(received.append)
    payload = {"action": "activate", "minimized": False, "demo": True}
    try:
        assert first.acquire_or_notify()
        assert not second.acquire_or_notify(payload=payload)
        assert received == [payload]
        second.release()
        assert not second.acquire_or_notify(payload={"action": "activate", "minimized": True})
        assert received == [payload, {"action": "activate", "minimized": True}]
        first.release()
        first.release()
        assert second.acquire_or_notify()
    finally:
        first.release()
        second.release()


def test_separate_config_directories(qapp, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("WUXIAN_CONFIG_DIR", str(tmp_path / "first"))
    first = SingleInstanceGuard()
    second = SingleInstanceGuard(tmp_path / "second")
    try:
        assert first.acquire_or_notify()
        assert second.acquire_or_notify()
        assert first._server_name != second._server_name
        assert first._server.isListening() and second._server.isListening()
    finally:
        second.release()
        first.release()


def test_live_lock_without_ipc_blocks_launch(qapp, tmp_path: Path) -> None:
    lock = QLockFile(str(tmp_path / ".wuxian-lyric.instance.lock"))
    lock.setStaleLockTime(0)
    assert lock.tryLock(0)
    guard = SingleInstanceGuard(tmp_path)
    try:
        assert not guard.acquire_or_notify(retry_ms=10, connect_timeout_ms=5)
        assert lock.isLocked()
    finally:
        guard.release()
        lock.unlock()


def test_allow_multiple_is_opt_in() -> None:
    assert not parse_args([]).allow_multiple
    assert parse_args(["--allow-multiple"]).allow_multiple
