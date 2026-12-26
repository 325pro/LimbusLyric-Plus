"""Lightweight PyQt5 -> PySide6 compatibility shim for optional community plugins.

Installs ``PyQt5`` module aliases backed by ``PySide6`` (including ``PyQt5.QtSvg`` /
``QSvgRenderer``), allowing existing ``LimbusLyric_Community_PC_*.zip`` plugins to run
natively under the host ``PySide6`` runtime on both Linux and Windows without mixed-binding
``TypeError`` crashes even when native ``PyQt5`` is installed in the environment.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
import types
from typing import Any

_SHIM_MARKER = "_wuxian_pyqt5_shim"
_SHIM_MODULES = (
    "PyQt5",
    "PyQt5.QtCore",
    "PyQt5.QtGui",
    "PyQt5.QtWidgets",
    "PyQt5.QtNetwork",
    "PyQt5.QtSvg",
)

# Qt6 scoped enum groups that PyQt5 code accesses as flat unscoped attributes.
_QT_NAMESPACE_ENUM_GROUPS: tuple[str, ...] = (
    "AlignmentFlag",
    "ApplicationAttribute",
    "AspectRatioMode",
    "BrushStyle",
    "CaseSensitivity",
    "CheckState",
    "ClipOperation",
    "ConnectionType",
    "ContextMenuPolicy",
    "Corner",
    "CursorShape",
    "DateFormat",
    "DayOfWeek",
    "DockWidgetArea",
    "DropAction",
    "Edge",
    "EventPriority",
    "FillRule",
    "FocusPolicy",
    "FocusReason",
    "GestureState",
    "GlobalColor",
    "ImageConversionFlag",
    "InputMethodHint",
    "ItemDataRole",
    "ItemFlag",
    "ItemSelectionMode",
    "Key",
    "KeyboardModifier",
    "LayoutDirection",
    "MaskMode",
    "MatchFlag",
    "MouseButton",
    "MouseEventFlag",
    "Orientation",
    "PenCapStyle",
    "PenJoinStyle",
    "PenStyle",
    "ScrollBarPolicy",
    "ScrollPhase",
    "ShortcutContext",
    "SizeHint",
    "SizeMode",
    "SortOrder",
    "TabFocusBehavior",
    "TextElideMode",
    "TextFlag",
    "TextFormat",
    "TextInteractionFlag",
    "TimeSpec",
    "TimerType",
    "ToolBarArea",
    "ToolButtonStyle",
    "TransformationMode",
    "UIEffect",
    "WidgetAttribute",
    "WindowFrameSection",
    "WindowModality",
    "WindowState",
    "WindowType",
)

_CLASS_ENUM_GROUPS: dict[tuple[str, str], tuple[str, ...]] = {
    ("QtCore", "QIODevice"): ("OpenModeFlag",),
    ("QtCore", "QIODeviceBase"): ("OpenModeFlag",),
    ("QtCore", "QEvent"): ("Type",),
    ("QtCore", "QEasingCurve"): ("Type",),
    ("QtCore", "QRegularExpression"): ("PatternOption", "MatchType", "MatchOption"),
    ("QtCore", "QDir"): ("Filter", "SortFlag"),
    ("QtCore", "QProcess"): ("ExitStatus", "ProcessChannel", "ProcessChannelMode", "ProcessError", "ProcessState"),
    ("QtGui", "QPainter"): ("RenderHint", "CompositionMode", "PixmapFragmentHint"),
    ("QtGui", "QFont"): ("Weight", "Style", "StyleStrategy", "HintingPreference", "Capitalization", "SpacingType"),
    ("QtGui", "QPalette"): ("ColorGroup", "ColorRole"),
    ("QtGui", "QImage"): ("Format", "InvertMode"),
    ("QtGui", "QKeySequence"): ("StandardKey", "SequenceFormat", "SequenceMatch"),
    ("QtGui", "QTextOption"): ("WrapMode", "Flag"),
    ("QtGui", "QTextCursor"): ("MoveOperation", "MoveMode", "SelectionType"),
    ("QtGui", "QGradient"): ("Spread", "CoordinateMode", "Type"),
    ("QtWidgets", "QDialog"): ("DialogCode",),
    ("QtWidgets", "QMessageBox"): ("StandardButton", "Icon", "ButtonRole"),
    ("QtWidgets", "QDialogButtonBox"): ("StandardButton", "ButtonRole", "ButtonLayout"),
    ("QtWidgets", "QFrame"): ("Shape", "Shadow", "StyleMask"),
    ("QtWidgets", "QSizePolicy"): ("Policy", "ControlType"),
    ("QtWidgets", "QLineEdit"): ("EchoMode", "ActionPosition"),
    ("QtWidgets", "QAbstractItemView"): ("SelectionMode", "SelectionBehavior", "EditTrigger", "ScrollMode", "ScrollHint", "DragDropMode"),
    ("QtWidgets", "QHeaderView"): ("ResizeMode",),
    ("QtWidgets", "QFileDialog"): ("FileMode", "Option", "AcceptMode", "ViewMode"),
    ("QtWidgets", "QTabWidget"): ("TabPosition", "TabShape"),
    ("QtWidgets", "QLayout"): ("SizeConstraint",),
    ("QtWidgets", "QScrollArea"): ("SizeAdjustPolicy",),
    ("QtWidgets", "QComboBox"): ("InsertPolicy", "SizeAdjustPolicy"),
    ("QtWidgets", "QPlainTextEdit"): ("LineWrapMode",),
    ("QtWidgets", "QTextEdit"): ("LineWrapMode", "AutoFormattingFlag"),
    ("QtWidgets", "QAbstractSlider"): ("SliderAction",),
    ("QtWidgets", "QSlider"): ("TickPosition",),
    ("QtWidgets", "QStyle"): ("StandardPixmap", "StateFlag", "PixelMetric", "ContentsType", "PrimitiveElement"),
    ("QtWidgets", "QGraphicsEffect"): ("ChangeFlag",),
    ("QtWidgets", "QSystemTrayIcon"): ("ActivationReason", "MessageIcon"),
}

_EXEC_COMPAT_CLASSES: tuple[tuple[str, str], ...] = (
    ("QtCore", "QCoreApplication"),
    ("QtCore", "QEventLoop"),
    ("QtCore", "QThread"),
    ("QtGui", "QGuiApplication"),
    ("QtGui", "QDrag"),
    ("QtWidgets", "QApplication"),
    ("QtWidgets", "QDialog"),
    ("QtWidgets", "QMenu"),
    ("QtWidgets", "QMessageBox"),
    ("QtWidgets", "QFileDialog"),
    ("QtWidgets", "QInputDialog"),
    ("QtWidgets", "QColorDialog"),
    ("QtWidgets", "QFontDialog"),
    ("QtWidgets", "QProgressDialog"),
    ("QtWidgets", "QErrorMessage"),
)


class _CompatNamespaceProxy:
    """Fallback proxy when a Qt namespace object does not allow direct setattr."""

    def __init__(self, target: Any, extras: dict[str, Any]) -> None:
        self._target = target
        self._extras = extras

    def __getattr__(self, name: str) -> Any:
        if name in self._extras:
            return self._extras[name]
        return getattr(self._target, name)

    def __dir__(self) -> list[str]:
        return sorted(set(dir(self._target)) | set(self._extras.keys()))


class _CompatModule(types.ModuleType):
    """Thin module proxy wrapping a PySide6 submodule with PyQt5 compatibility overrides."""

    def __init__(self, name: str, backing: types.ModuleType, overrides: dict[str, Any] | None = None) -> None:
        super().__init__(name)
        setattr(self, _SHIM_MARKER, True)
        self._backing = backing
        self._overrides: dict[str, Any] = dict(overrides or {})
        for k, v in self._overrides.items():
            setattr(self, k, v)

    def __getattr__(self, name: str) -> Any:
        if name in self._overrides:
            return self._overrides[name]
        return getattr(self._backing, name)

    def __dir__(self) -> list[str]:
        return sorted(set(dir(self._backing)) | set(self._overrides.keys()) | set(self.__dict__.keys()))


def qt_exec(obj: Any, *args: Any, **kwargs: Any) -> Any:
    """Invoke Qt6 ``exec()`` or Qt5 ``exec_()`` uniformly on dialogs, menus, or apps."""
    fn = getattr(obj, "exec", None)
    if callable(fn):
        return fn(*args, **kwargs)
    fn_legacy = getattr(obj, "exec_", None)
    if callable(fn_legacy):
        return fn_legacy(*args, **kwargs)
    raise AttributeError(f"{type(obj).__name__} has neither exec() nor exec_()")


def _iter_enum_members(enum_cls: Any) -> list[tuple[str, Any]]:
    members = getattr(enum_cls, "__members__", None)
    if isinstance(members, dict):
        return list(members.items())
    out: list[tuple[str, Any]] = []
    for attr in dir(enum_cls):
        if attr.startswith("_"):
            continue
        try:
            val = getattr(enum_cls, attr)
        except Exception:
            continue
        if not callable(val) and not isinstance(val, type) and (
            isinstance(val, (enum_cls, int)) or type(val).__name__ == getattr(enum_cls, "__name__", "")
        ):
            out.append((attr, val))
    return out


def _ensure_unscoped_enums(target: Any, group_names: tuple[str, ...]) -> dict[str, Any]:
    """Expose Qt6 scoped enum values directly on ``target`` where missing.

    Returns any attributes that could not be attached directly via ``setattr`` so a
    namespace proxy can serve them if needed.
    """
    overflow: dict[str, Any] = {}
    for group_name in group_names:
        enum_cls = getattr(target, group_name, None)
        if enum_cls is None:
            continue
        for member_name, member_val in _iter_enum_members(enum_cls):
            if hasattr(target, member_name):
                continue
            try:
                setattr(target, member_name, member_val)
            except (AttributeError, TypeError):
                overflow[member_name] = member_val
    return overflow


def _ensure_exec_compat(cls: Any) -> Any:
    """Ensure ``cls.exec_`` aliases ``cls.exec``; returns ``cls`` or a thin subclass if immutable."""
    if cls is None or hasattr(cls, "exec_") or not hasattr(cls, "exec"):
        return cls
    try:
        setattr(cls, "exec_", cls.exec)
        return cls
    except (AttributeError, TypeError):
        # Immutable C type fallback: create a transparent subclass with exec_.
        return type(cls.__name__, (cls,), {"exec_": cls.exec})


def _ensure_fontmetrics_width(qt_gui: types.ModuleType) -> None:
    fm = getattr(qt_gui, "QFontMetrics", None)
    if fm is not None and not hasattr(fm, "width") and hasattr(fm, "horizontalAdvance"):
        try:
            setattr(fm, "width", fm.horizontalAdvance)
        except (AttributeError, TypeError):
            pass


def _native_pyqt5_present() -> bool:
    """Return True if a real (non-shim) PyQt5 package is loaded or discoverable."""
    existing = sys.modules.get("PyQt5")
    if existing is not None:
        return not bool(getattr(existing, _SHIM_MARKER, False))
    try:
        return importlib.util.find_spec("PyQt5") is not None
    except Exception:
        return False


def is_pyqt5_shim_installed() -> bool:
    """Return True iff our PySide6-backed PyQt5 shim is currently active in sys.modules."""
    mod = sys.modules.get("PyQt5")
    if mod is None or not bool(getattr(mod, _SHIM_MARKER, False)):
        return False
    # Also ensure no native PyQt5 submodule (e.g., PyQt5.QtSvg) remained in sys.modules.
    for name in _SHIM_MODULES[1:]:
        sub = sys.modules.get(name)
        if sub is not None and not bool(getattr(sub, _SHIM_MARKER, False)):
            return False
    return True


def _load_pyside6_submodules() -> dict[str, types.ModuleType] | None:
    """Import core PySide6 submodules cleanly, returning None if PySide6 is absent."""
    try:
        qt_core = importlib.import_module("PySide6.QtCore")
        qt_gui = importlib.import_module("PySide6.QtGui")
        qt_widgets = importlib.import_module("PySide6.QtWidgets")
        qt_network = importlib.import_module("PySide6.QtNetwork")
    except ImportError:
        return None
    mods: dict[str, types.ModuleType] = {
        "QtCore": qt_core,
        "QtGui": qt_gui,
        "QtWidgets": qt_widgets,
        "QtNetwork": qt_network,
    }
    try:
        mods["QtSvg"] = importlib.import_module("PySide6.QtSvg")
    except ImportError:
        pass
    return mods


def _build_compat_submodules(pyside_mods: dict[str, types.ModuleType]) -> dict[str, _CompatModule]:
    """Apply PyQt5 API shims over PySide6 submodules and return compat module wrappers."""
    qt_core = pyside_mods["QtCore"]
    qt_gui = pyside_mods["QtGui"]
    qt_widgets = pyside_mods["QtWidgets"]
    qt_network = pyside_mods["QtNetwork"]

    core_overrides: dict[str, Any] = {}
    gui_overrides: dict[str, Any] = {}
    widgets_overrides: dict[str, Any] = {}
    network_overrides: dict[str, Any] = {}

    # Signal / Slot / Property aliases
    if hasattr(qt_core, "Signal"):
        core_overrides["pyqtSignal"] = qt_core.Signal
    if hasattr(qt_core, "Slot"):
        core_overrides["pyqtSlot"] = qt_core.Slot
    if hasattr(qt_core, "Property"):
        core_overrides["pyqtProperty"] = qt_core.Property
    qt_ver = str(getattr(qt_core, "QT_VERSION_STR", getattr(qt_core, "__version__", "6.0.0")))
    core_overrides["PYQT_VERSION_STR"] = qt_ver
    core_overrides["QT_VERSION_STR"] = qt_ver

    # Qt namespace scoped enums (Qt.AlignCenter, Qt.FramelessWindowHint, Qt.WA_DeleteOnClose, ...)
    qt_ns = getattr(qt_core, "Qt", None)
    if qt_ns is not None:
        overflow = _ensure_unscoped_enums(qt_ns, _QT_NAMESPACE_ENUM_GROUPS)
        if overflow:
            core_overrides["Qt"] = _CompatNamespaceProxy(qt_ns, overflow)

    # Scoped enums on common QtCore / QtGui / QtWidgets classes
    for mod_key, cls_name in _CLASS_ENUM_GROUPS:
        mod = pyside_mods.get(mod_key)
        if mod is None:
            continue
        cls = getattr(mod, cls_name, None)
        if cls is not None:
            _ensure_unscoped_enums(cls, _CLASS_ENUM_GROUPS[(mod_key, cls_name)])

    # In Qt6 QIODevice inherits OpenModeFlag from QIODeviceBase; make sure QIODevice exposes them.
    qiodev = getattr(qt_core, "QIODevice", None)
    qiodev_base = getattr(qt_core, "QIODeviceBase", None)
    if qiodev is not None and qiodev_base is not None:
        open_mode = getattr(qiodev_base, "OpenModeFlag", None)
        if open_mode is not None:
            for member_name, member_val in _iter_enum_members(open_mode):
                if not hasattr(qiodev, member_name):
                    try:
                        setattr(qiodev, member_name, member_val)
                    except (AttributeError, TypeError):
                        pass

    # Moved classes in Qt6: QAction / QActionGroup / QShortcut moved from QtWidgets -> QtGui
    for moved_name in ("QAction", "QActionGroup", "QShortcut"):
        moved_cls = getattr(qt_gui, moved_name, None)
        if moved_cls is not None:
            widgets_overrides[moved_name] = moved_cls
            gui_overrides[moved_name] = moved_cls

    # exec_() -> exec() compatibility across dialogs, menus, apps, event loops
    override_map = {
        "QtCore": core_overrides,
        "QtGui": gui_overrides,
        "QtWidgets": widgets_overrides,
        "QtNetwork": network_overrides,
    }
    for mod_key, cls_name in _EXEC_COMPAT_CLASSES:
        mod = pyside_mods.get(mod_key)
        if mod is None:
            continue
        cls = getattr(mod, cls_name, None)
        patched = _ensure_exec_compat(cls)
        if patched is not None and patched is not cls:
            override_map[mod_key][cls_name] = patched

    _ensure_fontmetrics_width(qt_gui)

    result: dict[str, _CompatModule] = {
        "QtCore": _CompatModule("PyQt5.QtCore", qt_core, core_overrides),
        "QtGui": _CompatModule("PyQt5.QtGui", qt_gui, gui_overrides),
        "QtWidgets": _CompatModule("PyQt5.QtWidgets", qt_widgets, widgets_overrides),
        "QtNetwork": _CompatModule("PyQt5.QtNetwork", qt_network, network_overrides),
    }
    if "QtSvg" in pyside_mods:
        qt_svg = pyside_mods["QtSvg"]
        svg_overrides: dict[str, Any] = {}
        for svg_cls_name in ("QSvgRenderer", "QSvgGenerator", "QSvgWidget"):
            svg_cls = getattr(qt_svg, svg_cls_name, None)
            if svg_cls is not None:
                svg_overrides[svg_cls_name] = svg_cls
        result["QtSvg"] = _CompatModule("PyQt5.QtSvg", qt_svg, svg_overrides)
    return result


def build_qt_compat_bundle() -> dict[str, Any]:
    """Return a PyQt5-compatible ``qt`` module dict backed by PySide6 for plugin ``host_api``.

    Raises ``ImportError`` if ``PySide6`` is not installed.
    """
    pyside_mods = _load_pyside6_submodules()
    if pyside_mods is None:
        raise ImportError("PySide6 is required to build the Qt compatibility bundle")
    compat_mods = _build_compat_submodules(pyside_mods)
    bundle: dict[str, Any] = {
        "QtCore": compat_mods["QtCore"],
        "QtGui": compat_mods["QtGui"],
        "QtWidgets": compat_mods["QtWidgets"],
        "QtNetwork": compat_mods["QtNetwork"],
        "Qt": compat_mods["QtCore"].Qt,
    }
    if "QtSvg" in compat_mods:
        bundle["QtSvg"] = compat_mods["QtSvg"]
    return bundle


def install_pyqt5_compat_shim(*, force: bool = True) -> bool:
    """Install PyQt5 -> PySide6 compatibility aliases into ``sys.modules``.

    Defaults to ``force=True`` so sandboxed plugins always bind ALL ``PyQt5.*`` imports
    (explicitly including ``PyQt5.QtSvg.QSvgRenderer`` -> ``PySide6.QtSvg.QSvgRenderer``)
    to the host ``PySide6`` runtime even if native ``PyQt5`` happens to be installed on
    the system, preventing mixed-binding ``TypeError`` failures in captcha rendering.
    Pass ``force=False`` to treat native ``PyQt5`` as authoritative.
    """
    if not force and _native_pyqt5_present():
        return False

    pyside_mods = _load_pyside6_submodules()
    if pyside_mods is None:
        return False

    if is_pyqt5_shim_installed():
        # Verify QtSvg is mapped too if PySide6.QtSvg is available.
        if "QtSvg" not in pyside_mods or (
            "PyQt5.QtSvg" in sys.modules
            and bool(getattr(sys.modules["PyQt5.QtSvg"], _SHIM_MARKER, False))
        ):
            return True

    if force:
        # Evict any pre-loaded native PyQt5 or PyQt5.* entries (including PyQt5.QtSvg)
        # so no native PyQt5 C++ binding can leak into PySide6 painters/QByteArrays.
        for mod_name in list(sys.modules.keys()):
            if mod_name == "PyQt5" or mod_name.startswith("PyQt5."):
                sys.modules.pop(mod_name, None)

    compat_mods = _build_compat_submodules(pyside_mods)

    root = types.ModuleType("PyQt5")
    root.__path__ = []  # mark as package so ``from PyQt5.QtCore import ...`` works (and blocks native fallback)
    setattr(root, _SHIM_MARKER, True)
    for sub_name, sub_mod in compat_mods.items():
        setattr(root, sub_name, sub_mod)

    sys.modules["PyQt5"] = root
    for sub_name, sub_mod in compat_mods.items():
        sys.modules[f"PyQt5.{sub_name}"] = sub_mod
    return True


def uninstall_pyqt5_compat_shim() -> None:
    """Remove PySide6-backed PyQt5 shim entries from ``sys.modules`` (leaves native PyQt5 intact)."""
    for name in _SHIM_MODULES:
        mod = sys.modules.get(name)
        if mod is not None and getattr(mod, _SHIM_MARKER, False):
            sys.modules.pop(name, None)
