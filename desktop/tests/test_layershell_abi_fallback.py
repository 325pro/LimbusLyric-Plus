"""Wayland QPA selection and Qt-private ABI regressions, without a compositor."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6 import QtCore

from wuxian_lyric.platform import linux_overlay as overlay
from wuxian_lyric.ui.dialogs import _format_diagnostics_for_feedback


@pytest.mark.parametrize("desktop", ["Niri", "KDE"])
@pytest.mark.parametrize("compatible", [True, False])
def test_wayland_qpa_probe(monkeypatch, desktop, compatible):
    monkeypatch.setattr(overlay, "_LAST_LAYERSHELL_PROBE_ERROR", "")
    env = {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": desktop, "DISPLAY": ":1"}
    error = "libQt6Gui.so.6: version Qt_6.8_PRIVATE_API not found"
    result = overlay.configure_preferred_linux_qpa(
        env, platform="linux",
        layer_shell_lib_finder=lambda: Path("bridge.so"),
        layer_shell_probe=lambda path: (compatible, "" if compatible else error),
        qt_plugin_root_finder=lambda env: None,
    )
    if compatible:
        assert result is None and "QT_QPA_PLATFORM" not in env
        assert not overlay.get_last_layer_shell_probe_error()
    else:
        assert result == env["QT_QPA_PLATFORM"] == "xcb"
        info = overlay.detect_linux_session(env)
        assert error in info.layer_shell_load_error
        assert "Arch/CachyOS" in info.notes


def test_default_probe_exhausts_candidates_without_forcing_missing_xwayland(monkeypatch):
    monkeypatch.setattr(overlay, "_LAST_LAYERSHELL_PROBE_ERROR", "")
    paths = [Path("first.so"), Path("second.so")]
    monkeypatch.setattr(overlay, "iter_layer_shell_library_candidates", lambda: paths)
    probe = Mock(side_effect=[(False, "Qt_6.8_PRIVATE_API"), (False, "missing symbol")])
    monkeypatch.setattr(overlay, "probe_layer_shell_library", probe)
    env = {"WAYLAND_DISPLAY": "wayland-0", "NIRI_SOCKET": "niri.sock"}
    assert overlay.configure_preferred_linux_qpa(env, platform="linux") is None
    assert "QT_QPA_PLATFORM" not in env and probe.call_count == 2
    assert "Qt_6.8_PRIVATE_API" in overlay.get_last_layer_shell_probe_error()

    monkeypatch.setattr(overlay, "probe_layer_shell_library", lambda path: (path == paths[1], "failed"))
    env["DISPLAY"] = ":1"
    assert overlay.configure_preferred_linux_qpa(
        env, platform="linux", qt_plugin_root_finder=lambda env: None
    ) is None
    assert "QT_QPA_PLATFORM" not in env and not overlay.get_last_layer_shell_probe_error()



def test_bridge_rejects_wrong_minor_and_tries_next_candidate(monkeypatch):
    old, local = Path("bundled.so"), Path("local.so")
    paths = [old]
    monkeypatch.setattr(overlay, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(overlay, "iter_layer_shell_library_candidates", lambda: paths.copy())
    monkeypatch.setattr(QtCore, "qVersion", lambda: "6.12.1")

    def load(path, mode):
        lib = Mock()
        lib.wuxian_ls_qt_version.return_value = b"6.8.3" if path == str(old) else b"6.12.0"
        return lib

    monkeypatch.setattr(overlay.ctypes, "CDLL", load)
    assert not overlay.probe_layer_shell_library(old)[0]
    rejected = overlay.LayerShellBridge()
    assert not rejected.loaded and rejected._abi_incompatible
    assert "6.8.3" in rejected.load_error and "6.12.1" in rejected.load_error

    paths.append(local)
    bridge = overlay.LayerShellBridge()
    assert bridge.loaded and bridge.library_path == local
    assert bridge.attempted_paths == paths
    assert not bridge.load_error and not bridge._abi_incompatible


def test_feedback_includes_private_abi_error():
    _, details = _format_diagnostics_for_feedback({
        "os": "linux", "session_type": "wayland", "qpa_platform": "xcb",
        "layer_shell_load_error": "/home/alice/libQt6Gui.so.6: Qt_6.8_PRIVATE_API not found",
    })
    assert "Qt_6.8_PRIVATE_API" in details and "/home/alice" not in details
    assert "XWayland" in details and "PKGBUILD.source" in details
