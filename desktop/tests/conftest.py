"""Shared pytest fixtures for WuxianLyric v3.0.0 test suite."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Guarantee headless Qt rendering when running tests on CI or Windows/Linux terminals.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if sys.platform == "win32" and Path(r"C:\Windows\Fonts").is_dir():
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

# Ensure `desktop/` is importable regardless of current working directory.
DESKTOP_DIR = Path(__file__).resolve().parent.parent
if str(DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(DESKTOP_DIR))


@pytest.fixture(scope="session")
def qapp():
    """Session-wide offscreen QApplication shared by all PySide6 tests."""
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication(["pytest", "-platform", "offscreen"])

    # Offscreen QPA on Windows does not always index system fonts automatically; load YaHei + Segoe explicitly.
    if sys.platform == "win32":
        fonts_dir = Path(r"C:\Windows\Fonts")
        for fname in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "segoeuib.ttf", "consola.ttf", "cour.ttf", "seguisym.ttf", "seguiemj.ttf"):
            fpath = fonts_dir / fname
            if fpath.is_file():
                QFontDatabase.addApplicationFont(str(fpath))
        fams = set(QFontDatabase.families())
        mono_subs = [f for f in ("Consolas", "Courier New", "Microsoft YaHei UI") if f in fams]
        if mono_subs:
            for alias in ("monospace", "Monospace", "Courier", "Courier New"):
                QFont.insertSubstitutions(alias, mono_subs)
        if "Microsoft YaHei UI" in fams:
            app.setFont(QFont("Microsoft YaHei UI", 10))
        elif "Microsoft YaHei" in fams:
            app.setFont(QFont("Microsoft YaHei", 10))

    yield app
    app.processEvents()


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Isolate config, data, and XDG directories inside tmp_path for safe unit tests."""
    cfg_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    xdg_cfg = tmp_path / "xdg_config"
    xdg_data = tmp_path / "xdg_data"
    for p in (cfg_dir, data_dir, xdg_cfg, xdg_data):
        p.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("WUXIAN_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("WUXIAN_DATA_DIR", str(data_dir))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_cfg))
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg_data))
    return {
        "root": tmp_path,
        "config": cfg_dir,
        "data": data_dir,
        "xdg_config": xdg_cfg,
        "xdg_data": xdg_data,
    }
