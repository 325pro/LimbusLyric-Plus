"""Cross-platform verified application updater."""

from __future__ import annotations

from .app_updater import (
    AppUpdater,
    UpdateCandidate,
    UpdateError,
    verify_file_sha256,
)

__all__ = [
    "AppUpdater",
    "UpdateCandidate",
    "UpdateError",
    "verify_file_sha256",
]
