"""Cross-platform adapter factory auto-selecting Linux (MPRIS2/X11/Wayland) or Windows (GSMTC/Win32)."""

from __future__ import annotations

import sys
from dataclasses import dataclass

from ..models import DesktopEnvironmentInfo
from .base import AudioClimaxMeter, MediaTracker, OverlayWindowHelper, SystemIntegration


@dataclass
class PlatformBundle:
    """Unified collection of active OS adapters for WuxianLyric."""

    media_tracker: MediaTracker
    overlay_helper: OverlayWindowHelper
    system: SystemIntegration
    climax_meter: AudioClimaxMeter
    env_info: DesktopEnvironmentInfo

    def close(self) -> None:
        try:
            self.media_tracker.close()
        except Exception:
            pass
        try:
            self.climax_meter.close()
        except Exception:
            pass


def create_platform_bundle(platform_override: str | None = None) -> PlatformBundle:
    """Create and return the OS-appropriate PlatformBundle cleanly for Linux or Windows."""
    target = (platform_override or sys.platform).lower()
    if target.startswith("win"):
        from .windows_media import WindowsMediaTracker
        from .windows_overlay import WindowsOverlayHelper
        from .windows_system import WindowsAudioClimaxMeter, WindowsSystemIntegration

        media_tracker: MediaTracker = WindowsMediaTracker()
        overlay_helper: OverlayWindowHelper = WindowsOverlayHelper()
        system: SystemIntegration = WindowsSystemIntegration()
        climax_meter: AudioClimaxMeter = WindowsAudioClimaxMeter()
        env_info = system.environment_info()
    else:
        from .linux_mpris import LinuxMprisMediaTracker
        from .linux_overlay import LinuxOverlayHelper
        from .linux_system import LinuxAudioClimaxMeter, LinuxSystemIntegration

        media_tracker = LinuxMprisMediaTracker()
        overlay_helper = LinuxOverlayHelper()
        system = LinuxSystemIntegration(
            layer_shell_loaded=overlay_helper.layer_shell_protocol_active,
            layer_shell_lib_loaded=overlay_helper.layer_shell_lib_loaded,
            layer_shell_protocol_active=overlay_helper.layer_shell_protocol_active,
            qpa_platform=overlay_helper.qpa_platform,
            overlay_helper=overlay_helper,
        )
        climax_meter = LinuxAudioClimaxMeter()
        env_info = system.environment_info()

    return PlatformBundle(
        media_tracker=media_tracker,
        overlay_helper=overlay_helper,
        system=system,
        climax_meter=climax_meter,
        env_info=env_info,
    )


__all__ = [
    "AudioClimaxMeter",
    "MediaTracker",
    "OverlayWindowHelper",
    "PlatformBundle",
    "SystemIntegration",
    "create_platform_bundle",
]
