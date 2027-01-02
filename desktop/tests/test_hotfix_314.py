"""Community playback regression cases for feedback #9. No live player required."""
import importlib.util
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from wuxian_lyric.core import splayer_bridge as sp
from wuxian_lyric.version import APP_VERSION, CORE_ENGINE_VERSION, RELEASE_ANNOUNCEMENT


@pytest.fixture
def plugin(monkeypatch):
    path = Path(__file__).resolve().parents[2] / "pc-extension/community_plugin_src/community_plugin.py"
    spec = importlib.util.spec_from_file_location("community_314", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_protocol_installed", lambda scheme: scheme in ("orpheus", "qqmusic"))
    monkeypatch.setattr(module, "_splayer_mcp_play_playlist", Mock(return_value=(False, 0, 1)))
    return module


def test_release_metadata(plugin):
    manifest = json.loads(Path(plugin.__file__).with_name("plugin.json").read_text(encoding="utf-8"))
    assert manifest["version"] == "1.5.3" and manifest["min_host"] == "2.0.0"
    assert plugin.USER_AGENT == "LimbusLyric-Community-PC/1.5.3"
    assert APP_VERSION == CORE_ENGINE_VERSION == "3.1.4-beta1"
    assert RELEASE_ANNOUNCEMENT["popup_enabled"] is False


@pytest.mark.parametrize("connected", [False, True])
@pytest.mark.parametrize("signal", ["process", "host", "active", "preference"])
@pytest.mark.parametrize("pid", ["", "456"])
def test_splayer_failure_only_opens_browser(plugin, monkeypatch, connected, signal, pid):
    running = {"SPlayer-Next"} if signal == "process" else set()
    monkeypatch.setattr(plugin, "_running_players", lambda: running)
    pref = "SPlayer-Next" if signal == "preference" else "跟随当前播放器"
    active = "SPlayer-Next" if signal == "active" else ""
    play = Mock(return_value=False)
    host = {"get_active_player": lambda: "SPlayer-Next" if signal == "host" else "",
            "is_splayer_connected": lambda: connected, "play_in_splayer": play}
    track = {"song_title": "Song", "artist": "Artist", "platform": "网易云音乐", "netease_song_id": "123"}
    single = plugin._resolve_listen_target("Song", "Artist", "网易云音乐", pref, host, active, "123")
    plan = plugin._playlist_target({"netease_playlist_id": pid}, [track], pref, active,
                                   threading.Event(), splayer_connected=connected, host=host)
    for result in (single, plan):
        assert result["splayer_fallback"] is True
        assert result["url"].startswith("https://")
    assert plan["copy"] and plan["url"].endswith("id=" + (pid or "123"))
    if connected:
        assert play.call_count == 2
        assert play.call_args.kwargs["netease_song_id"] == "123"
    else:
        play.assert_not_called()
        plugin._splayer_mcp_play_playlist.assert_not_called()


@pytest.mark.parametrize("pref", ["网易云音乐", "跟随当前播放器"])
def test_native_netease_without_splayer(plugin, monkeypatch, pref):
    running = {"网易云音乐"} if pref == "跟随当前播放器" else set()
    monkeypatch.setattr(plugin, "_running_players", lambda: running)
    host = {"is_splayer_connected": lambda: False, "get_active_player": lambda: ""}
    result = plugin._resolve_listen_target("Song", "", "网易云音乐", pref, host, netease_song_id="123")
    assert result["url"].startswith("orpheus://")


def test_playlist_legacy_host_can_start_first_track(plugin, monkeypatch):
    monkeypatch.setattr(plugin, "_running_players", lambda: {"SPlayer-Next"})
    host = {"play_track_seamless": lambda title, artist, platform: title == "Song"}
    plan = plugin._playlist_target({}, [{"song_title": "Song"}], "SPlayer-Next", "",
                                   threading.Event(), splayer_connected=True, host=host)
    assert plan["copy"] and "第 1 首" in plan["message"] and "url" not in plan


def test_queue_schema_and_id_priority(plugin):
    song = {"id": 123, "name": "Alias"}
    props = {"tracks": {"type": "array"}, "position": {"type": "string"}}
    assert plugin._mcp_track_args(song, props) == {"tracks": [song], "position": "end"}
    assert plugin._mcp_best_song("Song", "", [{"name": "Song"}, song], netease_song_id="123") == song


@pytest.mark.parametrize("success", [True, False])
def test_mcp_title_retry_exact_id_and_text_result(monkeypatch, success):
    queries, played = [], []
    match = {"id": 123, "title": "Alias"}
    def local(*args, **kwargs):
        packet = kwargs["json"]
        params = packet.get("params", {})
        result = {}
        if params.get("name") == "search_online_songs":
            query = params["arguments"]["query"]
            queries.append(query)
            result["tracks"] = [] if query != "Song" else [
                {"id": 1, "title": "Song", "artist": "Artist"}, match]
        elif params.get("name") == "play_track":
            played.append(params["arguments"]["track"])
            result["content"] = [{"type": "text", "text": json.dumps({"ok": success})}]
        reply = {"id": packet.get("id"), "result": result}
        return SimpleNamespace(headers={}, content=json.dumps(reply).encode())

    monkeypatch.setattr(sp, "_local", local)
    assert sp.play_track("Song", "Artist", "网易云音乐", netease_song_id="123", access_key="mock") is success
    assert queries == ["Song Artist", "Song"]
    assert played == [match]


def test_playback_poll_independent_of_running_review(monkeypatch):
    bridge = sp.SPlayerBridge(bridge_port=0, ai_review_store=Mock(), ai_lyric_store=Mock())
    monkeypatch.setattr(bridge, "poll", Mock())
    bridge.start()
    base = f"http://127.0.0.1:{bridge.bridge_port}"
    try:
        with requests.Session() as session:
            session.trust_env = False
            session.headers.update({"X-Limbus-Bridge": "limbus-splayer-v2", "X-Limbus-Client": "a" * 32})
            session.headers["X-Limbus-Token"] = session.get(base + "/pair", timeout=2).json()["token"]

            def poll(channel):
                return session.get(base + f"/{channel}-command/poll?wait=0", timeout=2).json()["command"]

            def report(channel, cmd, phase, **counts):
                payload = {k: cmd[k] for k in ("id", "claimToken", "action")}
                payload.update(status=phase, ok=True, **counts)
                return session.post(base + f"/{channel}-command/result", json=payload, timeout=2)

            assert poll("ai") is None and poll("playback") is None
            assert not bridge.request_playback_command("generate_review")["ok"]
            assert bridge.request_ai_command("generate_review")["ok"]
            review = poll("ai")
            assert report("ai", review, "running").json()["accepted"]
            assert bridge.request_playback_command("play_playlist", payload={"tracks": [{"title": "A"}]})["ok"]
            assert poll("ai") is None
            cmd = poll("playback")
            assert cmd["action"] == "play_playlist"
            assert report("playback", cmd, "running").json()["accepted"]
            for invalid in (True, 51, -1, 1.5, "1"):
                assert report("playback", cmd, "done", queuedCount=invalid).status_code == 400
            assert report("playback", cmd, "done", totalCount=True).status_code == 400
            assert report("playback", cmd, "done", queuedCount=1, totalCount=1).json()["accepted"]
            assert bridge.wait_playback_command(cmd["id"])["queuedCount"] == 1
            assert bridge.ai_command_status()["command"]["status"] == "running"
    finally:
        bridge.shutdown()


@pytest.mark.parametrize("first_ok", [True, False])
def test_playback_precedes_ai_and_mcp(monkeypatch, first_ok):
    bridge = sp.SPlayerBridge(ai_review_store=Mock(), ai_lyric_store=Mock())
    bridge._server = object()
    calls = []
    for name, queue in (("bridge", bridge._playback_commands), ("ai", bridge._ai_commands)):
        queue.poll()
        def finish(command_id, timeout, route=name, coordinator=queue):
            command = coordinator.status()["command"]
            calls.append(route)
            if command["action"] == "play_playlist":
                songs = command["payload"]["tracks"]
                assert len(songs) == 20 and songs[0]["neteaseSongId"] == "123"
                assert timeout == 35.0
            else:
                assert timeout == 12.0
            if route == "bridge" and not first_ok:
                return {"status": "pending"}
            coordinator.cancel_pending_ai_command(command_id)
            return {"ok": True, "status": "done", "queuedCount": 18}
        monkeypatch.setattr(queue, "wait_ai_command", finish)
    fallback = Mock(return_value=False)
    monkeypatch.setattr(sp, "play_track", fallback)
    assert bridge.play_track("Song")
    result = bridge.play_playlist([{"song_title": "Song", "netease_song_id": 123}] * 22)
    assert result["played"] and result["queued"] == 18 and result["total"] == 20
    assert result["via"] == ("bridge" if first_ok else "ai")
    assert calls == (["bridge"] if first_ok else ["bridge", "ai"]) * 2
    fallback.assert_not_called()


def test_mcp_search_timeout_releases_session(monkeypatch):
    sources, cleanup = [], []

    def local(method, port, path, **kwargs):
        if method == "DELETE":
            cleanup.append((path, kwargs["headers"]["mcp-session-id"], kwargs["timeout"]))
            return
        packet = kwargs["json"]
        params = packet.get("params", {})
        result = {}
        if params.get("name") == "search_online_songs":
            source = params["arguments"]["platform"]
            sources.append(source)
            if source == "netease":
                raise requests.ReadTimeout()
            result = {"tracks": [{"title": "Song", "artist": "Artist"}]}
        reply = {"id": packet.get("id"), "result": result}
        return SimpleNamespace(headers={"mcp-session-id": "test"}, content=json.dumps(reply).encode())

    monkeypatch.setattr(sp, "_local", local)
    assert sp.play_track("Song", "Artist", access_key="mock")
    assert sources[0] == "netease" and "qqmusic" in sources
    assert cleanup == [("/mcp", "test", 1.5)]


def test_community_direct_playlist_skips_mcp(plugin, monkeypatch):
    monkeypatch.setattr(plugin, "_running_players", lambda: {"SPlayer-Next"})
    play = Mock(return_value={"played": True, "queued": 2, "total": 2, "message": "queued"})
    tracks = [{"song_title": "A"}, {"song_title": "B"}]
    plan = plugin._playlist_target({}, tracks, "跟随当前播放器", "SPlayer-Next", threading.Event(),
                                   splayer_connected=True, host={"play_playlist_in_splayer": play})
    assert plan["message"] == "queued" and "url" not in plan
    play.assert_called_once_with(tracks)
    plugin._splayer_mcp_play_playlist.assert_not_called()
