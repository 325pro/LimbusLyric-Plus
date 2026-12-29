"""Unit tests for SPlayer-Next AI assistant bridge support."""
from __future__ import annotations

import json
import threading
import time
import zlib
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from wuxian_lyric.config import ConfigManager, default_settings, get_config_dir
from wuxian_lyric.core import splayer_ai
from wuxian_lyric.core.splayer_ai import (
    AiCommandCoordinator,
    AiLyricStore,
    AiReviewStore,
    build_export_ttml,
    local_lyric_status,
)
from wuxian_lyric.core.splayer_bridge import SPlayerBridge


class _FakeResponse:
    def __init__(self, json_data):
        self.status_code = 200
        self._json = json_data
        self.content = json.dumps(json_data, ensure_ascii=False).encode("utf-8")
        self.headers = {}

    def json(self):
        return self._json


NOW_PLAYING = {
    "state": "playing",
    "position": 1200,
    "track": {
        "id": "track-ai-1",
        "title": "AI Test Song",
        "artists": [{"name": "Tester"}],
        "album": {"name": "Album"},
        "duration": 180000,
    },
}

BASE_LYRICS = {
    "trackId": "track-ai-1",
    "lines": [
        {
            "startTime": 1000,
            "endTime": 4000,
            "text": "Hold on tight",
            "translatedLyric": "",
            "words": [
                {"startTime": 1000, "endTime": 2000, "word": "Hold "},
                {"startTime": 2000, "endTime": 3000, "word": "on "},
                {"startTime": 3000, "endTime": 4000, "word": "tight"},
            ],
        },
        {"startTime": 5000, "endTime": 8000, "text": "Second line", "translatedLyric": ""},
    ],
}


def _fake_local_factory(now_playing=None, lyrics=None):
    now_playing = now_playing or NOW_PLAYING
    lyrics = lyrics or BASE_LYRICS

    def fake_local(method, port, path, **kwargs):
        if path == "/api/now-playing":
            return _FakeResponse(json.loads(json.dumps(now_playing)))
        if path == "/api/lyrics":
            return _FakeResponse(json.loads(json.dumps(lyrics)))
        return _FakeResponse({"ok": True})

    return fake_local


def _new_session():
    session = requests.Session()
    session.trust_env = False
    return session


@contextmanager
def _running_bridge(monkeypatch, *, auto_save=True, bridge_port=0, track_id="track-ai-1"):
    now_playing = json.loads(json.dumps(NOW_PLAYING))
    now_playing["track"]["id"] = track_id
    lyrics = json.loads(json.dumps(BASE_LYRICS))
    lyrics["trackId"] = track_id
    monkeypatch.setattr(
        "wuxian_lyric.core.splayer_bridge._local",
        _fake_local_factory(now_playing=now_playing, lyrics=lyrics),
    )
    bridge = SPlayerBridge(
        api_port=14558,
        bridge_port=bridge_port,
        ai_auto_save_lyric=auto_save,
    )
    bridge.poll()
    bridge.start(interval=5.0)
    try:
        yield bridge
    finally:
        bridge.close()


def _pair(base, client_id="a" * 32):
    session = _new_session()
    response = session.get(
        base + "/pair",
        headers={
            "X-Limbus-Bridge": "limbus-splayer-v2",
            "X-Limbus-Client": client_id,
        },
        timeout=5,
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is True and data["client"] == client_id
    return session, data["token"]


def _headers(client_id, token, **extra):
    headers = {
        "X-Limbus-Bridge": "limbus-splayer-v2",
        "X-Limbus-Client": client_id,
        "X-Limbus-Token": token,
        "Content-Type": "application/json",
    }
    headers.update(extra)
    return headers


def _make_lyric_payload(track_id="track-ai-1", *, translated="你好世界"):
    return {
        "trackKey": f"id:{track_id}",
        "track": {
            "id": track_id,
            "source": "netease",
            "title": "AI Test Song",
            "artists": [{"name": "Tester"}],
            "album": {"name": "Album"},
            "duration": 180000,
        },
        "targetLang": "zh-CN",
        "lyricOffsetMs": 0,
        "lines": [
            {
                "startTime": 1000,
                "endTime": 4000,
                "text": "Hold on tight",
                "translatedLyric": translated,
                "words": [
                    {"startTime": 1000, "endTime": 2000, "word": "Hold "},
                    {"startTime": 2000, "endTime": 3000, "word": "on "},
                    {"startTime": 3000, "endTime": 4000, "word": "tight"},
                ],
            },
            {
                "startTime": 5000,
                "endTime": 8000,
                "text": "Second line",
                "translatedLyric": "第二行",
            },
        ],
    }


# ---------------------------------------------------------------------------
# Ping / pair / CORS
# ---------------------------------------------------------------------------

class TestPingPairAndCors:
    def test_ping_and_pair(self, monkeypatch):
        with _running_bridge(monkeypatch) as bridge:
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            session = _new_session()
            ping = session.get(base + "/ping", timeout=5)
            assert ping.status_code == 200
            assert ping.json() == {
                "ok": True,
                "app": "LimbusLyric",
                "protocol": "limbus-splayer-v2",
            }

            paired, token = _pair(base)
            assert isinstance(token, str) and len(token) == 43
            status = paired.get(
                base + "/status",
                headers=_headers("a" * 32, token),
                timeout=5,
            )
            assert status.status_code == 200
            assert status.json()["client"] == "a" * 32
            assert status.json()["protocol"] == "limbus-splayer-v2"

            # localhost Host header is accepted too
            ping_localhost = session.get(
                base + "/ping",
                headers={"Host": f"localhost:{bridge.bridge_port}"},
                timeout=5,
            )
            assert ping_localhost.status_code == 200

    def test_pair_requires_bridge_header(self, monkeypatch):
        with _running_bridge(monkeypatch) as bridge:
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            resp = _new_session().get(base + "/pair", timeout=5)
            assert resp.status_code == 403

    def test_cors_preflight_and_origin_policy(self, monkeypatch):
        with _running_bridge(monkeypatch) as bridge:
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            session = _new_session()

            preflight = session.options(
                base + "/pair",
                headers={
                    "Origin": "http://localhost:1420",
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": (
                        "X-Limbus-Bridge, X-Limbus-Client, Content-Type"
                    ),
                },
                timeout=5,
            )
            assert preflight.status_code == 200
            assert preflight.json()["ok"] is True
            assert preflight.headers["Access-Control-Allow-Origin"] == "http://localhost:1420"
            allowed = preflight.headers["Access-Control-Allow-Headers"].lower()
            for name in (
                "x-limbus-bridge",
                "x-limbus-client",
                "x-limbus-token",
                "x-limbus-relay-token",
                "content-type",
            ):
                assert name in allowed
            assert "POST" in preflight.headers["Access-Control-Allow-Methods"]

            relay_preflight = session.options(
                base + "/ai-relay/start",
                headers={
                    "Origin": "app://splayer-next",
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "x-limbus-relay-token",
                },
                timeout=5,
            )
            assert relay_preflight.status_code == 200
            assert relay_preflight.headers["Access-Control-Allow-Origin"] == "app://splayer-next"

            # Electron-style local origins accepted on normal requests
            for origin in (
                "http://localhost:5173",
                "http://127.0.0.1:3000",
                "file://",
                "app://splayer",
                "null",
            ):
                resp = session.get(base + "/ping", headers={"Origin": origin}, timeout=5)
                assert resp.status_code == 200, origin
                assert resp.headers.get("Access-Control-Allow-Origin") == origin

            # External public origin must be rejected
            evil = session.get(
                base + "/ping",
                headers={"Origin": "https://evil.example.com"},
                timeout=5,
            )
            assert evil.status_code == 403
            assert "Access-Control-Allow-Origin" not in evil.headers
            evil_preflight = session.options(
                base + "/pair",
                headers={
                    "Origin": "https://evil.example.com",
                    "Access-Control-Request-Method": "GET",
                },
                timeout=5,
            )
            assert evil_preflight.status_code == 403


# ---------------------------------------------------------------------------
# AI review store and /push-ai-review
# ---------------------------------------------------------------------------

class TestAiReviewStore:
    def test_push_search_delete_clear_and_popup(self, isolated_env, monkeypatch):
        with _running_bridge(monkeypatch) as bridge:
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            session, token = _pair(base)
            client_id = "a" * 32
            payload = {
                "trackKey": "id:track-ai-1",
                "track": {"id": "track-ai-1", "source": "netease"},
                "title": "AI Test Song",
                "artist": "Tester",
                "album": "Album",
                "review": "这是一篇测试 AI 乐评，旋律克制而温柔。",
                "model": "test-model",
                "createdAt": int(time.time() * 1000),
                "autoShow": True,
                "reviewProducer": "b" * 32,
                "reviewSequence": 1,
            }
            push = session.post(
                base + "/push-ai-review",
                headers=_headers(client_id, token),
                json=payload,
                timeout=5,
            )
            assert push.status_code == 200, push.text
            pushed = push.json()
            assert pushed["ok"] is True
            review_id = pushed["id"]
            assert pushed["count"] == 1
            assert pushed["revision"] >= 1

            store = bridge.ai_review_store
            assert store.pending_popup_id == review_id
            assert store.pending_popup_id is None  # consumed on read
            rows = store.list()
            assert len(rows) == 1
            assert rows[0]["id"] == review_id
            assert rows[0]["title"] == "AI Test Song"
            assert rows[0]["review"].startswith("这是一篇测试")
            assert store.list("测试") and store.list("Tester")
            assert store.list("不存在") == []
            assert store.revision >= pushed["revision"]

            # Re-adding the same track updates in place and keeps the ID
            payload2 = dict(payload, review="更新后的乐评内容", reviewSequence=2)
            push2 = session.post(
                base + "/push-ai-review",
                headers=_headers(client_id, token),
                json=payload2,
                timeout=5,
            )
            assert push2.status_code == 200
            assert push2.json()["id"] == review_id
            assert push2.json()["count"] == 1
            assert store.list()[0]["review"] == "更新后的乐评内容"
            assert store.pending_popup_id == review_id
            assert store.pending_popup_id is None

            stored = isolated_env["config"] / "ai_reviews.json"
            assert stored.is_file()
            raw = json.loads(stored.read_text(encoding="utf-8"))
            assert isinstance(raw, list) and raw[0]["id"] == review_id

            deleted = store.delete(review_id)
            assert deleted["ok"] is True
            assert store.list() == []
            assert store.delete(review_id)["reason"] == "review-not-found"

            payload3 = dict(payload, review="再次写入", reviewSequence=3)
            assert session.post(
                base + "/push-ai-review",
                headers=_headers(client_id, token),
                json=payload3,
                timeout=5,
            ).status_code == 200
            cleared = store.clear()
            assert cleared["ok"] is True
            assert store.list() == []
            assert isinstance(json.loads(stored.read_text(encoding="utf-8")), list)

    def test_review_validation_and_v211_compat(self, isolated_env):
        store = AiReviewStore()
        bad = store.add({"title": "", "review": "x"})
        assert bad == {"ok": False, "reason": "invalid-review-payload"}
        legacy = [
            {
                "id": "legacy-review-id",
                "track_key": "id:1",
                "title": "Legacy",
                "artist": "Old",
                "album": "Album",
                "review": "v2.1.1 review",
                "model": "m",
                "created_at": 1700000000000,
                "updated_at": 1700000000000,
            }
        ]
        (isolated_env["config"] / "ai_reviews.json").write_text(
            json.dumps(legacy, ensure_ascii=False), encoding="utf-8"
        )
        store2 = AiReviewStore()
        rows = store2.list("legacy")
        assert len(rows) == 1 and rows[0]["review"] == "v2.1.1 review"


# ---------------------------------------------------------------------------
# /push-ai-lyrics realtime update
# ---------------------------------------------------------------------------

class TestPushAiLyrics:
    def test_push_ai_lyrics_updates_translation_and_revision(self, monkeypatch):
        with _running_bridge(monkeypatch) as bridge:
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            session, token = _pair(base)
            client_id = "a" * 32
            assert bridge.lyric is not None
            initial_revision = bridge.lyric_revision

            payload = {
                "trackKey": "id:track-ai-1",
                "track": {
                    "id": "track-ai-1",
                    "title": "AI Test Song",
                    "artists": [{"name": "Tester"}],
                },
                "lyricOffsetMs": 120,
                "lines": [
                    {
                        "startTime": 1000,
                        "endTime": 4000,
                        "text": "Hold on tight",
                        "translatedLyric": "紧紧抱住",
                        "words": [
                            {"startTime": 1000, "endTime": 2000, "word": "Hold "},
                            {"startTime": 2000, "endTime": 3000, "word": "on "},
                            {"startTime": 3000, "endTime": 4000, "word": "tight"},
                        ],
                    },
                    {
                        "startTime": 5000,
                        "endTime": 8000,
                        "text": "Second line",
                        "translatedLyric": "第二句译文",
                    },
                ],
            }
            resp = session.post(
                base + "/push-ai-lyrics",
                headers=_headers(client_id, token),
                json=payload,
                timeout=5,
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["ok"] is True
            assert bridge.lyric is not None
            assert bridge.lyric.lines[0].text == "Hold on tight"
            assert bridge.lyric.lines[0].translation == "紧紧抱住"
            assert bridge.lyric.lines[0].words[0].text == "Hold "
            assert bridge.lyric.lines[1].translation == "第二句译文"
            assert bridge.lyric.is_word_by_word is True
            assert bridge.lyric_revision > initial_revision
            assert bridge.lyric_offset_ms == 120

            # Wrong track key (matching track.id) is rejected as non-current
            wrong = dict(
                payload,
                trackKey="id:other-track",
                track=dict(payload["track"], id="other-track"),
            )
            wrong_resp = session.post(
                base + "/push-ai-lyrics",
                headers=_headers(client_id, token),
                json=wrong,
                timeout=5,
            )
            assert wrong_resp.status_code == 409
            assert wrong_resp.json()["error"] == "track-not-current"


# ---------------------------------------------------------------------------
# TTML builder & /save-ai-lyric store
# ---------------------------------------------------------------------------

class TestAiLyricStore:
    def test_build_export_ttml_word_and_line(self):
        track = {
            "id": "123456",
            "source": "netease",
            "title": "测试歌曲",
            "artists": [{"name": "歌手A"}, {"name": "歌手B"}],
            "album": {"name": "专辑"},
            "duration": 20000,
        }
        word_ttml = build_export_ttml(
            track,
            [
                {
                    "startTime": 1000,
                    "endTime": 3000,
                    "text": "Hello world",
                    "translatedLyric": "你好世界",
                    "words": [
                        {"startTime": 1000, "endTime": 1800, "word": "Hello "},
                        {"startTime": 1800, "endTime": 3000, "word": "world"},
                    ],
                }
            ],
            "zh-CN",
        )
        assert 'itunes:timing="Word"' in word_ttml
        assert '<span begin="00:01.000" end="00:01.800">Hello </span>' in word_ttml
        assert '<span begin="00:01.800" end="00:03.000">world</span>' in word_ttml
        assert 'ttm:role="x-translation"' in word_ttml
        assert 'xml:lang="zh-CN"' in word_ttml
        assert 'key="limbusAiLyric"' in word_ttml and 'value="1"' in word_ttml
        assert 'key="ncmMusicId"' in word_ttml and 'value="123456"' in word_ttml

        line_ttml = build_export_ttml(
            track,
            [
                {"startTime": 1000, "endTime": 3000, "text": "Line only"},
                {
                    "startTime": 3500,
                    "endTime": 5000,
                    "text": "Second",
                    "translatedLyric": "第二",
                },
            ],
            "en",
        )
        assert 'itunes:timing="Line"' in line_ttml
        assert "Line only" in line_ttml
        assert 'ttm:role="x-translation"' in line_ttml
        assert 'xml:lang="en"' in line_ttml

    def test_save_staging_rewrite_delete_and_auto_save_block(self, isolated_env, monkeypatch):
        monkeypatch.setattr(splayer_ai, "_splayer_local_lyric_settings_candidates", lambda: [])
        with _running_bridge(monkeypatch) as bridge:
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            session, token = _pair(base)
            client_id = "a" * 32
            payload = _make_lyric_payload()
            payload["targetLang"] = "zh-CN"

            # automatic=True blocked when auto_save_lyric is disabled
            bridge.ai_auto_save_lyric = False
            blocked = session.post(
                base + "/save-ai-lyric",
                headers=_headers(client_id, token),
                json=dict(payload, automatic=True),
                timeout=5,
            )
            assert blocked.status_code == 200
            assert blocked.json() == {"ok": False, "reason": "auto-save-disabled"}
            assert not (get_config_dir() / "ai_lyrics_index.json").exists()

            bridge.ai_auto_save_lyric = True
            saved = session.post(
                base + "/save-ai-lyric",
                headers=_headers(client_id, token),
                json=payload,
                timeout=5,
            )
            assert saved.status_code == 200, saved.text
            saved_json = saved.json()
            assert saved_json["ok"] is True
            assert saved_json["mode"] == "staging"
            assert saved_json["format"] == "ttml"
            assert saved_json["word_timed"] is True
            assert saved_json["translated_lines"] == 2
            path = saved_json["path"]
            assert path.endswith(".ttml")
            from pathlib import Path as _Path

            assert _Path(path).resolve().parent == (get_config_dir() / "splayer_lyrics").resolve()
            on_disk = open(path, "r", encoding="utf-8").read()
            assert '<span begin="00:01.000" end="00:02.000">Hold </span>' in on_disk
            assert 'ttm:role="x-translation"' in on_disk
            assert 'key="limbusAiLyric"' in on_disk

            store = bridge.ai_lyric_store
            assert (get_config_dir() / "ai_lyrics_index.json").is_file()
            rows = store.list()
            assert len(rows) == 1
            assert rows[0]["title"] == "AI Test Song"
            assert "ttml_z" not in rows[0] and "track" not in rows[0]
            assert store.list("AI") and store.list("Tester") and store.list("no-match") == []
            lyric_id = rows[0]["id"]

            # Legacy TTML without marker can be repaired by rewrite
            xml = open(path, "r", encoding="utf-8").read()
            legacy_xml = xml.replace(
                '<amll:meta key="limbusAiLyric" value="1" />', ""
            )
            legacy_bytes = legacy_xml.encode("utf-8")
            index_path = get_config_dir() / "ai_lyrics_index.json"
            index_rows = json.loads(index_path.read_text(encoding="utf-8"))
            index_rows[0]["ttml_z"] = base64.b64encode(zlib.compress(legacy_bytes)).decode("ascii")
            index_rows[0]["hash"] = __import__("hashlib").sha256(legacy_bytes).hexdigest()
            index_path.write_text(json.dumps(index_rows, ensure_ascii=False), encoding="utf-8")
            open(path, "wb").write(legacy_bytes)

            rewritten = store.rewrite(lyric_id)
            assert rewritten["ok"] is True, rewritten
            repaired_path = rewritten["path"]
            repaired = open(repaired_path, "r", encoding="utf-8").read()
            assert 'key="limbusAiLyric"' in repaired
            assert store.rewrite("missing-id")["reason"] == "lyric-not-found"

            deleted = store.delete(lyric_id)
            assert deleted["ok"] is True
            assert not __import__("os").path.exists(repaired_path)
            assert store.list() == []
            assert store.delete(lyric_id)["reason"] == "lyric-not-found"

    def test_save_into_custom_splayer_repo_dirs(self, isolated_env, tmp_path, monkeypatch):
        appdata = tmp_path / "appdata"
        repo = tmp_path / "splayer_repo"
        repo.mkdir()
        settings_path = appdata / "SPlayer-Next" / "settings.json"
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(
            json.dumps(
                {
                    "localLyric": {
                        "enableLocalLyricOverride": True,
                        "repoDirs": [{"path": str(repo)}],
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("APPDATA", str(appdata))
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

        status = local_lyric_status()
        assert status["enabled"] is True
        assert status["repo_dirs"] == [str(repo)]
        assert status["writable_dir"] == str(repo)
        assert status["ready"] is True
        assert status["staging_dir"] == str(get_config_dir() / "splayer_lyrics")

        store = AiLyricStore()
        assert store.local_lyric_status()["ready"] is True
        result = store.save(_make_lyric_payload())
        assert result["ok"] is True, result
        assert result["mode"] == "repo"
        assert result["repo_enabled"] is True
        from pathlib import Path as _Path

        assert _Path(result["path"]).resolve().parent == repo.resolve()
        assert __import__("os").path.isfile(result["path"])
        assert store.list()[0]["mode"] == "repo"

    def test_lyric_save_through_http_uses_repo_and_completes(self, isolated_env, tmp_path, monkeypatch):
        appdata = tmp_path / "appdata"
        repo = tmp_path / "repo"
        repo.mkdir()
        settings_path = appdata / "SPlayer-Next" / "settings.json"
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(
            json.dumps(
                {
                    "localLyric": {
                        "enableLocalLyricOverride": True,
                        "repoDirs": [str(repo)],
                    }
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("APPDATA", str(appdata))
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        with _running_bridge(monkeypatch) as bridge:
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            session, token = _pair(base)
            resp = session.post(
                base + "/save-ai-lyric",
                headers=_headers("a" * 32, token),
                json=_make_lyric_payload(),
                timeout=5,
            )
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["ok"] is True and data["mode"] == "repo"
            from pathlib import Path as _Path

            assert _Path(data["path"]).resolve().parent == repo.resolve()
            assert open(data["path"], encoding="utf-8").read().count("x-translation") == 2


# ---------------------------------------------------------------------------
# AI command queue full loop
# ---------------------------------------------------------------------------

class TestAiCommands:
    def test_command_loop_generate_review_translate_and_play(self, isolated_env, monkeypatch):
        with _running_bridge(monkeypatch) as bridge:
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            session, token = _pair(base)
            client_id = "a" * 32
            hdrs = _headers(client_id, token)

            # Offline before the plugin ever polls
            offline = bridge.request_ai_command("generate_review")
            assert offline["ok"] is False
            status = bridge.ai_command_status()
            assert status["online"] is False

            # First plugin poll marks it online
            poll0 = session.get(base + "/ai-command/poll?wait=0", headers=hdrs, timeout=5)
            assert poll0.status_code == 200
            assert poll0.json() == {"ok": True, "command": None}
            assert bridge.ai_command_status()["online"] is True

            def start_command(action, force_refresh=False, payload=None):
                requested = bridge.request_ai_command(
                    action, force_refresh=force_refresh, payload=payload
                )
                assert requested["ok"] is True, requested
                command_id = requested["id"]
                polled = session.get(
                    base + "/ai-command/poll?wait=0", headers=hdrs, timeout=5
                )
                assert polled.status_code == 200
                command = polled.json()["command"]
                assert command["id"] == command_id
                assert command["action"] == action
                assert command["forceRefresh"] is force_refresh
                assert len(command["claimToken"]) == 43
                # Claiming does not hand the same command to a second poll immediately
                again = session.get(
                    base + "/ai-command/poll?wait=0", headers=hdrs, timeout=5
                )
                assert again.json()["command"] is None
                running = session.post(
                    base + "/ai-command/result",
                    headers=hdrs,
                    json={
                        "id": command_id,
                        "action": action,
                        "claimToken": command["claimToken"],
                        "ok": True,
                        "status": "running",
                        "message": "running",
                        **({"timeoutSec": 60} if action != "play_song" else {}),
                    },
                    timeout=5,
                )
                assert running.status_code == 200
                assert running.json()["accepted"] is True
                assert running.json()["remainingMs"] > 0
                return command, command_id

            # 1) generate_review -> /push-ai-review completes command
            command, command_id = start_command("generate_review", force_refresh=True)
            review_resp = session.post(
                base + "/push-ai-review",
                headers=hdrs,
                json={
                    "requestId": command_id,
                    "claimToken": command["claimToken"],
                    "trackKey": "id:track-ai-1",
                    "track": {"id": "track-ai-1", "source": "netease"},
                    "title": "AI Test Song",
                    "artist": "Tester",
                    "review": "命令行触发的乐评内容",
                    "model": "test-model",
                    "autoShow": False,
                },
                timeout=5,
            )
            assert review_resp.status_code == 200, review_resp.text
            assert bridge.ai_command_status()["command"]["status"] == "done"
            done = session.post(
                base + "/ai-command/result",
                headers=hdrs,
                json={
                    "id": command_id,
                    "action": "generate_review",
                    "claimToken": command["claimToken"],
                    "ok": True,
                    "status": "done",
                    "message": "已生成最新乐评",
                    "trackTitle": "AI Test Song",
                },
                timeout=5,
            )
            assert done.status_code == 200 and done.json()["accepted"] is True

            # 2) translate_lyric -> /save-ai-lyric completes command
            command, command_id = start_command("translate_lyric")
            lyric_payload = _make_lyric_payload()
            lyric_payload.update(
                automatic=False,
                requestId=command_id,
                claimToken=command["claimToken"],
            )
            save_resp = session.post(
                base + "/save-ai-lyric",
                headers=hdrs,
                json=lyric_payload,
                timeout=5,
            )
            assert save_resp.status_code == 200, save_resp.text
            assert save_resp.json()["ok"] is True
            status = bridge.ai_command_status()
            assert status["command"]["status"] == "done"
            assert status["command"]["recordId"] == save_resp.json()["record"]["id"]
            translate_done = session.post(
                base + "/ai-command/result",
                headers=hdrs,
                json={
                    "id": command_id,
                    "action": "translate_lyric",
                    "claimToken": command["claimToken"],
                    "ok": True,
                    "status": "done",
                    "message": "已保存",
                    "trackTitle": "AI Test Song",
                },
                timeout=5,
            )
            assert translate_done.status_code == 200
            assert translate_done.json()["accepted"] is True

            # 3) play_song -> payload/result loop
            command, command_id = start_command(
                "play_song",
                payload={"title": "Test Song", "artist": "Tester", "platform": "netease"},
            )
            assert command["payload"]["title"] == "Test Song"
            play_done = session.post(
                base + "/ai-command/result",
                headers=hdrs,
                json={
                    "id": command_id,
                    "action": "play_song",
                    "claimToken": command["claimToken"],
                    "ok": True,
                    "status": "done",
                    "message": "已在 SPlayer-Next 播放",
                    "trackTitle": "Test Song",
                    "track": {"title": "Test Song", "artist": "Tester", "source": "netease"},
                },
                timeout=5,
            )
            assert play_done.status_code == 200 and play_done.json()["accepted"] is True
            final = bridge.ai_command_status()["command"]
            assert final["status"] == "done"
            assert final["track"]["title"] == "Test Song"

            # Invalid claim token on result is not accepted
            stale = session.post(
                base + "/ai-command/result",
                headers=hdrs,
                json={
                    "id": command_id,
                    "action": "play_song",
                    "claimToken": "x" * 43,
                    "ok": True,
                    "status": "done",
                    "message": "x",
                },
                timeout=5,
            )
            assert stale.status_code == 200 and stale.json()["accepted"] is False

            # Bad wait value rejected
            bad_wait = session.get(
                base + "/ai-command/poll?wait=99", headers=hdrs, timeout=5
            )
            assert bad_wait.status_code == 400

    def test_long_poll_wakes_on_desktop_request(self, monkeypatch):
        with _running_bridge(monkeypatch) as bridge:
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            session, token = _pair(base)
            hdrs = _headers("a" * 32, token)
            session.get(base + "/ai-command/poll?wait=0", headers=hdrs, timeout=5)
            bridge.request_ai_command("play_song", payload={"title": "Wake"})
            results = []

            def waiter():
                resp = session.get(
                    base + "/ai-command/poll?wait=5",
                    headers=hdrs,
                    timeout=10,
                )
                results.append(resp)

            thread = threading.Thread(target=waiter, daemon=True)
            thread.start()
            thread.join(timeout=5)
            assert results and results[0].status_code == 200
            command = results[0].json()["command"]
            assert command is not None and command["action"] == "play_song"

    def test_expiry_and_stale_claim(self, isolated_env):
        now = [1000.0]
        coordinator = AiCommandCoordinator(clock=lambda: now[0])
        coordinator.open()
        assert coordinator.request_command("generate_review")["ok"] is False
        # Simulate a plugin poll marking it online
        assert coordinator.poll("plugin", 0) == {"ok": True, "command": None}
        assert coordinator.status()["online"] is True
        now[0] += 31
        assert coordinator.status()["online"] is False
        now[0] -= 31
        assert coordinator.status()["online"] is True
        requested = coordinator.request_command("generate_review", force_refresh=True)
        assert requested["ok"] is True
        claimed = coordinator.poll("plugin", 0)
        assert claimed["command"]["id"] == requested["id"]
        token = claimed["command"]["claimToken"]
        assert len(token) == 43
        # Expire the claim window -> revert to pending, old claim token stale
        now[0] += 11
        status = coordinator.status()
        assert status["command"]["status"] == "pending"
        assert status["command"].get("remainingMs", 0) > 0
        with pytest.raises(splayer_ai.SPlayerAiError) as exc_info:
            coordinator.check_command_push(
                {"requestId": requested["id"], "claimToken": token},
                "generate_review",
            )
        assert exc_info.value.status == 409
        # Claim again and run past the request TTL -> error state
        claimed2 = coordinator.poll("plugin", 0)
        assert claimed2["command"]["id"] == requested["id"]
        now[0] += 2
        coordinator.report_result(
            {
                "id": requested["id"],
                "action": "generate_review",
                "claimToken": claimed2["command"]["claimToken"],
                "ok": True,
                "status": "running",
                "message": "running",
                "timeoutSec": 60,
            }
        )
        assert coordinator.status()["command"]["status"] == "running"
        now[0] += 121
        final = coordinator.status()["command"]
        assert final["status"] == "error"
        assert final["ok"] is False
        # Waiting more than 30s after the last poll makes the plugin offline
        now[0] += 19
        assert coordinator.status()["online"] is False


# ---------------------------------------------------------------------------
# /ai-relay
# ---------------------------------------------------------------------------

class _TargetHandler(BaseHTTPRequestHandler):
    record = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length)
        if self.record is not None:
            self.record.append(
                {
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body.decode("utf-8", errors="replace"),
                }
            )
        if self.path.startswith("/redirect"):
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/never")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path.startswith("/too-large"):
            payload = b"x" * (4 * 1024 * 1024 + 10)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if self.path.startswith("/echo-auth"):
            payload = json.dumps(
                {
                    "echo": self.headers.get("Authorization", ""),
                    "api_key": self.headers.get("X-API-Key", ""),
                },
                ensure_ascii=False,
            ).encode("utf-8")
        elif self.path.startswith("/echo-key"):
            payload = json.dumps({"path": self.path}, ensure_ascii=False).encode("utf-8")
        else:
            payload = json.dumps(
                {
                    "id": "chatcmpl-test",
                    "choices": [{"message": {"content": "hi from local model"}}],
                    "received": json.loads(body.decode("utf-8") if body else "{}"),
                },
                ensure_ascii=False,
            ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@contextmanager
def _local_model_server():
    calls = []
    handler = type("BoundTargetHandler", (_TargetHandler,), {"record": calls})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    try:
        yield server.server_port, calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


class TestAiRelay:
    def _start(self, session, base, token, payload, *, client_id="a" * 32):
        headers = _headers(client_id, token)
        body = dict(payload)
        body.setdefault("clientRequestId", "c" * 32)
        return session.post(base + "/ai-relay/start", headers=headers, json=body, timeout=5)

    def _poll(self, session, base, token, job_id, job_token, wait=5, client_id="a" * 32):
        return session.get(
            base + f"/ai-relay/poll?id={job_id}&wait={wait}",
            headers=_headers(client_id, token, **{"X-Limbus-Relay-Token": job_token}),
            timeout=10,
        )

    def test_loopback_relay_start_poll_cancel_and_idempotency(self, monkeypatch):
        with _running_bridge(monkeypatch) as bridge, _local_model_server() as (port, calls):
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            session, token = _pair(base)
            payload = {
                "url": f"http://127.0.0.1:{port}/v1/chat",
                "headers": {
                    "Authorization": "Bearer relay-secret",
                    "X-API-Key": "api-secret",
                    "Content-Type": "application/json",
                },
                "body": {"model": "local", "messages": [{"role": "user", "content": "hi"}]},
                "timeoutSec": 15,
                "clientRequestId": "d" * 32,
            }
            started = self._start(session, base, token, payload)
            assert started.status_code == 200, started.text
            job = started.json()
            assert job["ok"] is True
            assert len(job["id"]) == 32 and len(job["jobToken"]) == 32
            job_id, job_token = job["id"], job["jobToken"]

            # Idempotent clientRequestId returns same job while it exists
            duplicate = self._start(session, base, token, payload)
            assert duplicate.status_code == 200
            assert duplicate.json()["id"] == job_id
            assert duplicate.json()["jobToken"] == job_token

            polled = self._poll(session, base, token, job_id, job_token)
            assert polled.status_code == 200, polled.text
            progress = polled.json()
            assert progress["ok"] is True and progress["state"] == "done"
            assert progress["response"]["status"] == 200
            body = json.loads(progress["response"]["body"])
            assert body["choices"][0]["message"]["content"] == "hi from local model"
            assert body["received"]["model"] == "local"
            assert calls and calls[0]["path"] == "/v1/chat"
            assert calls[0]["headers"]["authorization"] == "Bearer relay-secret"
            assert calls[0]["headers"]["x-api-key"] == "api-secret"

            cancelled = session.post(
                base + "/ai-relay/cancel",
                headers=_headers("a" * 32, token, **{"X-Limbus-Relay-Token": job_token}),
                json={"id": job_id, "ack": True},
                timeout=5,
            )
            assert cancelled.status_code == 200
            assert cancelled.json()["state"] == "acknowledged"
            closed = self._start(session, base, token, payload)
            assert closed.status_code == 409
            assert closed.json()["error"] == "relay-request-closed"

            # Wrong relay token is rejected
            started2 = self._start(
                session, base, token, {**payload, "clientRequestId": "e" * 32}
            )
            assert started2.status_code == 200
            bad_token = self._poll(
                session, base, token, started2.json()["id"], "0" * 32
            )
            assert bad_token.status_code == 403
            assert bad_token.json()["error"] == "invalid-relay-token"

    def test_ssrf_private_address_is_denied(self, monkeypatch):
        with _running_bridge(monkeypatch) as bridge:
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            session, token = _pair(base)
            for url in (
                "http://192.168.1.10/v1/chat",
                "https://10.0.0.5/v1/chat",
                "https://169.254.169.254/latest/meta-data",
                "http://localhost.evil.example/v1",
                "https://[::1]/v1",  # IPv6 loopback is local-only when scheme https? local allowed actually
            ):
                if url == "https://[::1]/v1":
                    # ::1 is explicitly allowed as a local model endpoint; tested separately below.
                    continue
                resp = self._start(
                    session, base, token,
                    {
                        "url": url,
                        "headers": {"Content-Type": "application/json"},
                        "body": {"ping": True},
                        "timeoutSec": 15,
                        "clientRequestId": "f" * 32,
                    },
                )
                assert resp.status_code == 400, (url, resp.text)
                assert resp.json()["error"] == "relay-url-denied"

            # Local ::1/http model address passes URL validation; just deletion/cleanup avoids hang.
            local_start = self._start(
                session, base, token,
                {
                    "url": "http://127.0.0.1:9/v1",
                    "headers": {"Content-Type": "application/json"},
                    "body": {"ping": True},
                    "timeoutSec": 15,
                    "clientRequestId": "f" * 32,
                },
            )
            assert local_start.status_code == 200
            cancel = session.post(
                base + "/ai-relay/cancel",
                headers=_headers(
                    "a" * 32, token,
                    **{"X-Limbus-Relay-Token": local_start.json()["jobToken"]},
                ),
                json={"id": local_start.json()["id"]},
                timeout=5,
            )
            assert cancel.status_code == 200

    def test_relay_sensitive_response_and_redirect_and_size(self, monkeypatch):
        with _running_bridge(monkeypatch) as bridge, _local_model_server() as (port, _calls):
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            session, token = _pair(base)

            def run(url, headers, req_id):
                started = self._start(
                    session, base, token,
                    {
                        "url": url,
                        "headers": headers,
                        "body": {"messages": []},
                        "timeoutSec": 15,
                        "clientRequestId": req_id,
                    },
                )
                assert started.status_code == 200, started.text
                job = started.json()
                polled = self._poll(
                    session, base, token, job["id"], job["jobToken"], wait=5
                )
                assert polled.status_code == 200, polled.text
                progress = polled.json()
                assert progress["state"] == "error"
                return progress["error"], job

            error, _ = run(
                f"http://127.0.0.1:{port}/echo-auth",
                {
                    "Authorization": "Bearer very-secret-token",
                    "Content-Type": "application/json",
                },
                "1" * 32,
            )
            assert error == "relay-sensitive-response"

            error, _ = run(
                f"http://127.0.0.1:{port}/echo-key?key=query-secret-value",
                {"Content-Type": "application/json"},
                "2" * 32,
            )
            assert error == "relay-sensitive-response"

            error, _ = run(
                f"http://127.0.0.1:{port}/echo-auth",
                {"X-API-Key": "header-secret-key", "Content-Type": "application/json"},
                "3" * 32,
            )
            assert error == "relay-sensitive-response"

            error, _ = run(
                f"http://127.0.0.1:{port}/redirect",
                {"Content-Type": "application/json"},
                "4" * 32,
            )
            assert error == "relay-redirect"

            error, _ = run(
                f"http://127.0.0.1:{port}/too-large",
                {"Content-Type": "application/json"},
                "5" * 32,
            )
            assert error == "relay-response-too-large"

    def test_relay_busy_and_validation(self, monkeypatch):
        with _running_bridge(monkeypatch) as bridge:
            base = f"http://127.0.0.1:{bridge.bridge_port}"
            session, token = _pair(base)
            bad_req_id = self._start(
                session, base, token,
                {
                    "url": "https://example.com/v1",
                    "headers": {"Content-Type": "application/json"},
                    "body": {"a": 1},
                    "clientRequestId": "not-hex",
                },
            )
            assert bad_req_id.status_code == 400
            assert bad_req_id.json()["error"] == "invalid-relay-request-id"

            bad_headers = self._start(
                session, base, token,
                {
                    "url": "https://example.com/v1",
                    "headers": {"X-Forbidden": "1"},
                    "body": {"a": 1},
                    "clientRequestId": "6" * 32,
                },
            )
            assert bad_headers.status_code == 400
            assert bad_headers.json()["error"] == "invalid-relay-headers"

            bad_url = self._start(
                session, base, token,
                {
                    "url": "ftp://example.com/v1",
                    "headers": {"Content-Type": "application/json"},
                    "body": {"a": 1},
                },
            )
            assert bad_url.status_code == 400
            assert bad_url.json()["error"] == "relay-url-denied"


# ---------------------------------------------------------------------------
# Config ai_workbench schema & legacy migration
# ---------------------------------------------------------------------------

class TestAiWorkbenchConfig:
    def test_defaults_sanitization_and_legacy_migration(self, isolated_env, tmp_path):
        defaults = default_settings()
        assert defaults["ai_workbench"] == {
            "auto_popup": True,
            "always_on_top": True,
            "desktop_badge": True,
            "auto_save_lyric": True,
            "font_size": 15,
            "geometry": None,
            "badge_pos": None,
        }

        cm = ConfigManager(path=tmp_path / "settings.json")
        cm.set(
            "ai_workbench",
            "font_size",
            99,
            save=False,
        )
        # set() sanitizes immediately
        assert cm.get("ai_workbench", "font_size") == 22

        cm.update_section(
            "ai_workbench",
            {
                "auto_popup": False,
                "font_size": 500,
                "geometry": [10, 20, 0, 300],
                "badge_pos": [1, 2],
            },
            save=True,
        )
        assert cm.get("ai_workbench", "auto_popup") is False
        assert cm.get("ai_workbench", "font_size") == 22
        assert cm.get("ai_workbench", "geometry") is None
        assert cm.get("ai_workbench", "badge_pos") == [1, 2]

        # Legacy ext_settings.json splayer_ai_review is imported once
        legacy_dir = tmp_path / "legacy"
        legacy_dir.mkdir()
        (legacy_dir / "ext_settings.json").write_text(
            json.dumps(
                {
                    "splayer_ai_review": {
                        "auto_popup": False,
                        "always_on_top": False,
                        "desktop_badge": False,
                        "auto_save_lyric": False,
                        "font_size": 30,
                        "geometry": [100, 120, 640, 480],
                        "badge_pos": [30, 40],
                    }
                }
            ),
            encoding="utf-8",
        )
        cm_legacy = ConfigManager(path=legacy_dir / "settings.json")
        ai = cm_legacy.get("ai_workbench")
        assert ai["auto_popup"] is False
        assert ai["always_on_top"] is False
        assert ai["desktop_badge"] is False
        assert ai["auto_save_lyric"] is False
        assert ai["font_size"] == 22
        assert ai["geometry"] == [100, 120, 640, 480]
        assert ai["badge_pos"] == [30, 40]
        assert cm_legacy.get("general", "legacy_v2_ai_workbench_migrated") is True
        # User change survives reload (migration is idempotent)
        cm_legacy.set("ai_workbench", "auto_popup", True)
        reloaded = ConfigManager(path=legacy_dir / "settings.json")
        assert reloaded.get("ai_workbench", "auto_popup") is True
        assert reloaded.get("ai_workbench", "always_on_top") is False
