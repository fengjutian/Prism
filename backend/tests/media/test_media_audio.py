"""Generated audio provider and tool gating."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.media.audio import configured, generate_audio
from app.services.tooling.builtin.media_audio import MEDIA_AUDIO_TOOL, ensure_media_audio_tools

MP3 = b"ID3fake-mp3-body"


def _configure(monkeypatch) -> None:
    monkeypatch.setattr(settings, "media_audio_base_url", "https://audio.example/v1")
    monkeypatch.setattr(settings, "media_audio_api_key", "sk-audio-secret")
    monkeypatch.setattr(settings, "media_audio_model", "test-tts-model")


def test_unconfigured_audio_provider_reports_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "media_audio_base_url", "")
    monkeypatch.setattr(settings, "media_audio_api_key", "")
    assert configured() is False
    with pytest.raises(AppError):
        generate_audio("hello")


def test_generate_audio_posts_speech_request(monkeypatch):
    _configure(monkeypatch)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=MP3, headers={"content-type": "audio/mpeg"})

    audio, suffix = generate_audio(
        "hello", voice="nova", response_format="mp3", transport=httpx.MockTransport(handler)
    )
    assert audio == MP3
    assert suffix == ".mp3"
    assert seen[0].url == "https://audio.example/v1/audio/speech"
    assert seen[0].headers["Authorization"] == "Bearer sk-audio-secret"


def test_generate_audio_error_does_not_echo_api_key(monkeypatch):
    _configure(monkeypatch)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"message": "upstream failed"}})

    with pytest.raises(AppError) as excinfo:
        generate_audio("hello", transport=httpx.MockTransport(handler))
    assert "sk-audio-secret" not in str(excinfo.value.message)
    assert "sk-audio-secret" not in str(excinfo.value.details)


def test_audio_tool_is_registered_only_when_configured(monkeypatch):
    monkeypatch.setattr(settings, "media_audio_base_url", "")
    monkeypatch.setattr(settings, "media_audio_api_key", "")
    with SessionLocal() as db:
        assert ensure_media_audio_tools(db) == []

    _configure(monkeypatch)
    with SessionLocal() as db:
        assert ensure_media_audio_tools(db) == [MEDIA_AUDIO_TOOL]
        assert (
            db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == MEDIA_AUDIO_TOOL))
            is not None
        )
        db.rollback()
