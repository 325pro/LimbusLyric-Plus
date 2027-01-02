"""Focused, offline regressions for SPlayer routing and tiling compositors."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from wuxian_lyric.core import splayer_bridge as sp
from wuxian_lyric.models import TrackInfo


@pytest.mark.parametrize("pending", [False, True])
def test_direct_play_before_mcp(monkeypatch, pending):
    bridge = sp.SPlayerBridge(ai_lyric_store=Mock(), ai_review_store=Mock())
    bridge._server = object()
    commands = bridge._ai_commands = Mock()
    commands.status.return_value = {"online": True}
    commands.request_command.return_value = {"ok": True, "id": "cmd"}
    commands.wait_ai_command.return_value = {"status": "pending" if pending else "done", "ok": not pending}

    def fallback(*args, **kwargs):
        commands.cancel_pending_ai_command.assert_called_once_with("cmd")
        return True

    mcp = Mock(side_effect=fallback)
    monkeypatch.setattr(sp, "play_track", mcp)
    if pending:
        assert bridge.play_track("Song", "Singer", "QQ音乐")
        mcp.assert_called_once()
    else:
        assert bridge.play_track(TrackInfo(title="Song", artist="Singer", source_platform="qq"))
        commands.cancel_pending_ai_command.assert_not_called()
        mcp.assert_not_called()
    commands.request_command.assert_called_once_with(
        "play_song", False, payload={"title": "Song", "artist": "Singer", "platform": "qqmusic"})
    commands.wait_ai_command.assert_called_once_with("cmd", timeout=12.0)
    assert bridge._wake.is_set()


def test_enabled_mcp_config_preferred(tmp_path):
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    first.write_text('{"mcp":{"enabled":false,"port":14559}}', encoding="utf-8")
    second.write_text('{"mcp":{"enabled":true,"port":15000}}', encoding="utf-8")
    assert sp.discover_splayer_mcp_config([first, second])["port"] == 15000
    assert sp.discover_splayer_mcp_config([first])["enabled"] is False


@pytest.mark.parametrize("source_key", ["platform", "source", None])
def test_playlist_search_platform(monkeypatch, source_key):
    path = Path(__file__).resolve().parents[2] / "pc-extension/community_plugin_src/community_plugin.py"
    spec = importlib.util.spec_from_file_location("community_test", path)
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    monkeypatch.setattr(plugin, "_splayer_mcp_config", lambda: {"port": 14559})
    calls = []
    props = {"query": {}}
    if source_key:
        props[source_key] = {}

    def post(url, *, json, **kwargs):
        result = {}
        if json["method"] == "tools/list":
            result = {"tools": [{"name": "search_online_songs", "inputSchema": {"properties": props}}]}
        elif json["method"] == "tools/call":
            name, args = json["params"]["name"], json["params"]["arguments"]
            calls.append((name, args))
            if name == "search_online_songs":
                hits = [] if args.get(source_key) == "qqmusic" else [{"id": 1, "name": "Song"}]
                result = {"structuredContent": {"songs": hits}}
        return SimpleNamespace(headers={}, status_code=200, text="{}", json=lambda: {"result": result})

    monkeypatch.setattr(requests, "Session", lambda: SimpleNamespace(post=post, close=lambda: None))
    tracks = [{"song_title": "Song", "platform": p} for p in ("QQ音乐", "酷狗")]
    assert plugin._splayer_mcp_play_playlist(tracks) == (True, 2, 2)
    searches = [args for name, args in calls if name == "search_online_songs"]
    if source_key:
        assert [args[source_key] for args in searches] == ["qqmusic", "netease", "kugou"]
    else:
        assert searches == [{"query": "Song"}] * 2
    assert [name for name, _ in calls if name != "search_online_songs"] == ["play_track", "add_to_queue"]


def test_badge_and_island_fixed_size(qapp):
    from wuxian_lyric.ui.ai_workbench import AiDesktopBadge
    from wuxian_lyric.ui.theme import resolve_palette
    from wuxian_lyric.overlays.dynamic_island_window import DynamicIslandWindow

    helper = Mock(layer_shell_protocol_active=True)
    controller = SimpleNamespace(overlay_helper=helper, palette=resolve_palette(),
                                 review_count=lambda: 0, badge_pos=lambda: None)
    badge = AiDesktopBadge(controller)
    helper.configure_overlay_window.assert_called_once_with(
        badge, click_through=False, fullscreen_layer=False, anchor_top=False, namespace="wuxian-ai-badge")
    badge.set_count(125)
    assert badge.minimumSize() == badge.maximumSize() == badge.sizeHint()
    helper.apply_wayland_margins.assert_called()
    island = DynamicIslandWindow()
    island.amount = 1.0
    island._place()
    assert island.minimumSize() == island.maximumSize() == island._target_size
    badge.close()
    island.close()


def test_unmapped_handle_destroyed_before_binding(monkeypatch):
    from wuxian_lyric.platform import linux_overlay as linux

    events = []
    widget = Mock(_wuxian_ls_bound=False)
    widget.isVisible.return_value = False
    widget.windowHandle.return_value.destroy.side_effect = lambda: events.append("destroy")
    widget.setWindowFlags.side_effect = lambda flags: events.append("flags")
    helper = Mock(_session_info=SimpleNamespace(desktop_env="sway", session_type="wayland"))
    helper._can_use_layer_shell.return_value = True
    helper._bridge.configure_window.side_effect = lambda *a, **kw: events.append("bind") or True
    monkeypatch.setattr(linux, "_get_qwindow_cpp_pointer", lambda *a, **kw: 1)
    monkeypatch.setattr(linux, "_install_wayland_move_margin_filter", lambda *a: None)
    linux.LinuxOverlayHelper.configure_overlay_window(helper, widget, click_through=False)
    assert events == ["destroy", "flags", "bind"]
    widget.show.assert_not_called()
