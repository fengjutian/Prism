"""Voice STT/TTS service and tool gating."""

from __future__ import annotations

import time

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services import voice
from app.services.tooling.builtin.voice import VOICE_TRANSCRIBE_TOOL, ensure_voice_tools


def _configure(monkeypatch) -> None:
    monkeypatch.setattr(settings, "voice_base_url", "https://voice.example/v1")
    monkeypatch.setattr(settings, "voice_api_key", "sk-voice-secret")
    monkeypatch.setattr(settings, "voice_stt_model", "test-stt")
    monkeypatch.setattr(settings, "voice_tts_model", "test-tts")


def test_unconfigured_voice_reports_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "voice_base_url", "")
    monkeypatch.setattr(settings, "voice_api_key", "")
    assert voice.configured() is False
    with pytest.raises(AppError):
        voice.transcribe(b"audio")


def test_transcribe_posts_multipart_and_reads_text(monkeypatch):
    _configure(monkeypatch)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"text": "hello world"})

    text = voice.transcribe(
        b"RIFFfake",
        filename="note.wav",
        content_type="audio/wav",
        language="en",
        transport=httpx.MockTransport(handler),
    )
    assert text == "hello world"
    assert seen[0].url == "https://voice.example/v1/audio/transcriptions"
    assert seen[0].headers["Authorization"] == "Bearer sk-voice-secret"


def test_synthesize_posts_speech_request(monkeypatch):
    _configure(monkeypatch)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"ID3fake-mp3")

    audio, suffix = voice.synthesize("hello", transport=httpx.MockTransport(handler))
    assert audio == b"ID3fake-mp3"
    assert suffix == ".mp3"
    assert seen[0].url == "https://voice.example/v1/audio/speech"


def test_voice_status_api_reports_configuration(client, monkeypatch):
    _configure(monkeypatch)
    response = client.get("/api/v1/voice/status")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["configured"] is True
    assert payload["stt_configured"] is True
    assert payload["tts_configured"] is True


def test_voice_tool_is_registered_only_when_stt_configured(monkeypatch):
    monkeypatch.setattr(settings, "voice_base_url", "")
    monkeypatch.setattr(settings, "voice_api_key", "")
    with SessionLocal() as db:
        assert ensure_voice_tools(db) == []

    _configure(monkeypatch)
    with SessionLocal() as db:
        assert ensure_voice_tools(db) == [VOICE_TRANSCRIBE_TOOL]
        assert (
            db.scalar(
                select(ToolDefinition.id).where(ToolDefinition.name == VOICE_TRANSCRIBE_TOOL)
            )
            is not None
        )
        db.rollback()


def test_voice_profiles_crud_and_synthesize_uses_default_voice(client, monkeypatch):
    _configure(monkeypatch)
    captured: dict[str, str] = {}

    def fake_synthesize(text, *, voice="", response_format="mp3", transport=None):
        captured["voice"] = voice
        return b"mp3", ".mp3"

    monkeypatch.setattr(voice, "synthesize", fake_synthesize)
    created = client.post(
        "/api/v1/voice/voices",
        json={
            "name": "温暖女声",
            "provider_voice": "nova",
            "description": "客服默认音色",
            "language": "zh",
            "is_default": True,
        },
    )
    assert created.status_code == 201, created.text
    voice_id = created.json()["id"]

    assert [item["provider_voice"] for item in client.get("/api/v1/voice/voices").json()] == ["nova"]
    synthesized = client.post("/api/v1/voice/synthesize", json={"text": "hello"})
    assert synthesized.status_code == 200, synthesized.text
    assert captured["voice"] == "nova"

    patched = client.patch(
        f"/api/v1/voice/voices/{voice_id}",
        json={"provider_voice": "alloy"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["provider_voice"] == "alloy"

    deleted = client.delete(f"/api/v1/voice/voices/{voice_id}")
    assert deleted.status_code == 204
    assert client.get("/api/v1/voice/voices").json() == []


def test_voice_stream_ws_emits_partial_and_final(client, make_key, monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(settings, "voice_stream_enabled", True)
    monkeypatch.setattr(settings, "voice_stream_partial_interval_seconds", 0.2)

    def fake_transcribe(data, **kwargs):
        return "hello" if len(data) <= 3 else "hello world"

    monkeypatch.setattr(voice, "transcribe", fake_transcribe)
    token = make_key("admin")
    with client.websocket_connect(f"/api/v1/voice/stream?token={token}") as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_bytes(b"abc")
        partial = ws.receive_json()
        assert partial == {"type": "partial", "text": "hello"}
        time.sleep(0.25)
        ws.send_bytes(b"def")
        partial = ws.receive_json()
        assert partial == {"type": "partial", "text": "hello world"}
        ws.send_json({"type": "stop"})
        final = ws.receive_json()
        assert final == {"type": "final", "text": "hello world"}

