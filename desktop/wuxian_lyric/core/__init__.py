"""Public desktop engine API. No Qt objects, worker threads or network I/O on import."""
from .lyric_parser import (
    compute_lyric_body_sha256, merge_translation_strict, parse_lrc, parse_lyric, parse_ttml,
    serialize_parsed_lyric_to_lrc,
)
from .lyric_providers import LyricProviderEngine, fetch_fallback_cover_url, score_candidate
from .local_lyrics import (
    find_local_lyrics, load_local_lyrics, restore_online_lyrics, save_local_lyrics,
    scan_local_lyrics, to_lrc, to_ttml, writeback_splayer_lyrics,
)
from .playback_clock import PlaybackClockEngine, build_mode_frame
from .splayer_ai import (
    AiCommandCoordinator, AiLyricStore, AiReviewStore, SPlayerAiError, SPlayerAiRelay,
    build_export_ttml, local_lyric_status,
)
from .splayer_bridge import (
    SPlayerBridge, export_splayer_plugins, parse_now_playing, parse_splayer_lyrics,
    play_track, sync_splayer_plugins,
)

__all__ = [
    "compute_lyric_body_sha256", "merge_translation_strict", "parse_lrc", "parse_lyric",
    "parse_ttml", "serialize_parsed_lyric_to_lrc", "LyricProviderEngine",
    "fetch_fallback_cover_url", "score_candidate",
    "find_local_lyrics", "load_local_lyrics", "restore_online_lyrics", "save_local_lyrics",
    "scan_local_lyrics", "to_lrc", "to_ttml", "writeback_splayer_lyrics",
    "PlaybackClockEngine", "build_mode_frame", "SPlayerBridge", "export_splayer_plugins",
    "parse_now_playing", "parse_splayer_lyrics", "play_track", "sync_splayer_plugins",
    "AiCommandCoordinator", "AiLyricStore", "AiReviewStore", "SPlayerAiError",
    "SPlayerAiRelay", "build_export_ttml", "local_lyric_status",
]
