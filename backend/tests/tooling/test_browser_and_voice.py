import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services import voice
from app.services.browser.stability import wait_for_stable


def test_separate_speech_credentials(monkeypatch):
    for prefix in ("voice", "voice_stt", "voice_tts"):
        host = prefix.replace("_", "-")
        monkeypatch.setattr(settings, prefix + "_base_url", f"https://{host}.example/v1/")
        monkeypatch.setattr(settings, prefix + "_api_key", host)

    def respond(request):
        stt = request.url.path == "/v1/audio/transcriptions"
        host = "voice-stt" if stt else "voice-tts"
        assert request.url.host == host + ".example"
        assert request.headers["Authorization"] == "Bearer " + host
        return httpx.Response(200, json={"text": "hello"}) if stt else httpx.Response(200, content=b"ok")

    transport = httpx.MockTransport(respond)
    assert voice.transcribe(b"sample", transport=transport) == "hello"
    assert voice.synthesize("hello", transport=transport) == (b"ok", ".mp3")
    monkeypatch.setattr(settings, "voice_stt_api_key", "")
    assert not voice.stt_configured() and voice.tts_configured()
    with pytest.raises(AppError):
        voice.transcribe(b"sample", transport=transport)
    monkeypatch.setattr(settings, "voice_stt_base_url", "")
    assert voice.stt_configured()


def test_browser_recovers_after_navigation():
    client = AsyncMock()
    sample = {"result": {"value": {"pending": [], "documentStart": 2}}}
    client.send.side_effect = [RuntimeError("Execution context was destroyed")] + [sample] * 15
    assert asyncio.run(wait_for_stable(client, "", 2000))["stable"]
    client.send.side_effect = RuntimeError("Target closed")
    with pytest.raises(RuntimeError, match="Target closed"):
        asyncio.run(wait_for_stable(client, "", 2000))
