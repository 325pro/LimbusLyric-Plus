"""Optional pluggable extensions and PyQt5 -> PySide6 compatibility layer."""

from __future__ import annotations

from .community_manager import (
    CommunityPluginError,
    CommunityPluginManager,
    CommunityPluginManifest,
    CommunityPluginStatus,
    StagedPluginInstall,
)
from .qt_compat import (
    build_qt_compat_bundle,
    install_pyqt5_compat_shim,
    is_pyqt5_shim_installed,
    qt_exec,
    uninstall_pyqt5_compat_shim,
)

__all__ = [
    "CommunityPluginError",
    "CommunityPluginManager",
    "CommunityPluginManifest",
    "CommunityPluginStatus",
    "StagedPluginInstall",
    "build_qt_compat_bundle",
    "install_pyqt5_compat_shim",
    "is_pyqt5_shim_installed",
    "qt_exec",
    "uninstall_pyqt5_compat_shim",
]
