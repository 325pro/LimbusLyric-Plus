"""Shared UI components, dark-glass theme system, and lazy UX dialogs for WuxianLyric."""

from .dialogs import (
    FEEDBACK_CATEGORIES,
    BeginnerTutorialDialog,
    FeedbackDialog,
    FontLibraryDialog,
    LyricEditorDialog,
    ReleaseAnnouncementDialog,
    build_feedback_payload,
    load_registered_custom_fonts,
    should_show_announcement,
)
from .ai_workbench import (
    AiDesktopBadge,
    AiWorkbenchController,
    AiWorkbenchWindow,
)
from .display_area_widget import (
    DisplayAreaCard,
    format_area_badge,
    format_area_summary,
    resolve_normalized_area,
    sanitize_custom_area,
)
from .linux_welcome import LinuxWelcomeDialog, should_show_linux_welcome
from .main_window import MainWindow
from .theme import (
    DEFAULT_CUSTOM_COLORS,
    DEFAULT_THEME_ID,
    THEME_PRESETS,
    build_app_stylesheet,
    build_custom_palette,
    build_default_cover_bytes,
    build_octagram_icon,
    build_octagram_pixmap,
    get_asset_path,
    list_theme_presets,
    load_default_cover_pixmap,
    load_octagram_logo_pixmap,
    resolve_palette,
)

__all__ = [
    "DEFAULT_CUSTOM_COLORS",
    "DEFAULT_THEME_ID",
    "FEEDBACK_CATEGORIES",
    "THEME_PRESETS",
    "AiDesktopBadge",
    "AiWorkbenchController",
    "AiWorkbenchWindow",
    "BeginnerTutorialDialog",
    "DisplayAreaCard",
    "FeedbackDialog",
    "FontLibraryDialog",
    "LinuxWelcomeDialog",
    "LyricEditorDialog",
    "MainWindow",
    "ReleaseAnnouncementDialog",
    "build_app_stylesheet",
    "build_custom_palette",
    "build_default_cover_bytes",
    "build_feedback_payload",
    "build_octagram_icon",
    "build_octagram_pixmap",
    "format_area_badge",
    "format_area_summary",
    "get_asset_path",
    "list_theme_presets",
    "load_default_cover_pixmap",
    "load_octagram_logo_pixmap",
    "load_registered_custom_fonts",
    "resolve_normalized_area",
    "resolve_palette",
    "sanitize_custom_area",
    "should_show_announcement",
    "should_show_linux_welcome",
]
