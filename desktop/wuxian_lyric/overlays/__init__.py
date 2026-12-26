"""Unified overlay surfaces and strict 3-mode coordinator for WuxianLyric v3.0.0.

Re-exports:
- ``OverlayManager``: strict 3-mode coordinator for simultaneous overlay rendering
- ``TeleprompterWindow``: full-screen 3D artistic teleprompter with Display Area
- ``DesktopBarWindow``: classic draggable/lockable lyric bar (3 backplates, 6 motions)
- ``DynamicIslandWindow``: top pill capsule (4 transitions, hover dodge/expand)
- ``DisplayAreaMath``: Danmaku-style display area geometry math
- ``LyricMotionEngine``: deterministic 8-entrance / 10-exit motion engine
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .display_area import DisplayAreaMath
from .motion_engine import LyricMotionEngine

if TYPE_CHECKING:
    from .desktop_bar_window import DesktopBarWindow
    from .dynamic_island_window import DynamicIslandWindow
    from .overlay_manager import OverlayManager
    from .teleprompter_window import TeleprompterWindow

__all__ = [
    "OverlayManager",
    "TeleprompterWindow",
    "DesktopBarWindow",
    "DynamicIslandWindow",
    "DisplayAreaMath",
    "LyricMotionEngine",
]

_LAZY_QT_EXPORTS: dict[str, tuple[str, str]] = {
    "OverlayManager": (".overlay_manager", "OverlayManager"),
    "TeleprompterWindow": (".teleprompter_window", "TeleprompterWindow"),
    "DesktopBarWindow": (".desktop_bar_window", "DesktopBarWindow"),
    "DynamicIslandWindow": (".dynamic_island_window", "DynamicIslandWindow"),
}


def __getattr__(name: str) -> Any:
    spec = _LAZY_QT_EXPORTS.get(name)
    if spec is not None:
        import importlib

        mod_name, attr_name = spec
        module = importlib.import_module(mod_name, __name__)
        value = getattr(module, attr_name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
