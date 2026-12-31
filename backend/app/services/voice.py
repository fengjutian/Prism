"""OpenAI-compatible speech-to-text and text-to-speech service."""

from __future__ import annotations

from urllib.parse import urlsplit

import httpx

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

_TTS_FORMATS = {
    "mp3": ".mp3",
    "wav": ".wav",
    "opus": ".opus",
    "aac": ".aac",
    "flac": ".flac",
}
_MEDIA_TYPES = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "opus": "audio/ogg",
    "aac": "audio/aac",
    "flac": "audio/flac",
}


def _provider(*, stt: bool) -> tuple[str, str]:
    # Never send a shared credential to an overridden host.
    if stt:
        url, key = settings.voice_stt_base_url, settings.voice_stt_api_key
    else:
        url, key = settings.voice_tts_base_url, settings.voice_tts_api_key
    if url.strip() or key.strip():
        return url.strip(), key.strip()
    return settings.voice_base_url.strip(), settings.voice_api_key.strip()


def stt_configured() -> bool:
    return bool(all(_provider(stt=True)) and settings.voice_stt_model.strip())


def tts_configured() -> bool:
    return bool(all(_provider(stt=False)) and settings.voice_tts_model.strip())


def configured() -> bool:
    return stt_configured() or tts_configured()


def _endpoint(path: str, base: str) -> str:
    base = base.rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.query or parsed.fragment:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "语音服务地址无效，请检查 VOICE_BASE_URL",
            status_code=503,
        )
    return f"{base}{path}"


def _headers(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def transcribe(
    data: bytes,
    *,
    filename: str = "audio.wav",
    content_type: str = "application/octet-stream",
    language: str = "",
    transport: httpx.BaseTransport | None = None,
) -> str:
    base, key = _provider(stt=True)
    if not stt_configured():
        raise AppError(ErrorCode.INTERNAL_ERROR, "语音 STT provider 未配置", status_code=503)
    if not data:
        raise AppError(ErrorCode.VALIDATION_ERROR, "音频不能为空", status_code=422)
    if len(data) > settings.voice_stt_max_bytes:
        raise AppError(ErrorCode.VALIDATION_ERROR, "音频超过体积上限", status_code=413)
    form = {"model": settings.voice_stt_model.strip(), "response_format": "json"}
    if language.strip():
        form["language"] = language.strip()
    try:
        with httpx.Client(
            timeout=settings.voice_timeout_seconds,
            follow_redirects=False,
            transport=transport,
        ) as client:
            response = client.post(
                _endpoint("/audio/transcriptions", base),
                headers=_headers(key),
                data=form,
                files={"file": (filename, data, content_type)},
            )
            response.raise_for_status()
            body = response.json()
    except AppError:
        raise
    except (httpx.HTTPError, ValueError, TypeError):
        raise AppError(ErrorCode.INTERNAL_ERROR, "语音转写请求失败", status_code=502) from None
    text = body.get("text") if isinstance(body, dict) else None
    if not isinstance(text, str):
        raise AppError(ErrorCode.INTERNAL_ERROR, "语音转写 provider 未返回 text", status_code=502)
    return text.strip()


def synthesize(
    text: str,
    *,
    voice: str = "",
    response_format: str = "mp3",
    transport: httpx.BaseTransport | None = None,
) -> tuple[bytes, str]:
    base, key = _provider(stt=False)
    if not tts_configured():
        raise AppError(ErrorCode.INTERNAL_ERROR, "语音 TTS provider 未配置", status_code=503)
    if not text.strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "text 不能为空", status_code=422)
    fmt = (response_format or "mp3").strip().lower()
    if fmt not in _TTS_FORMATS:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"不支持的音频格式：{fmt}", status_code=422)
    payload = {
        "model": settings.voice_tts_model.strip(),
        "input": text.strip(),
        "voice": (voice or settings.voice_tts_voice).strip() or "alloy",
        "response_format": fmt,
    }
    try:
        with httpx.Client(
            timeout=settings.voice_timeout_seconds,
            follow_redirects=False,
            transport=transport,
        ) as client:
            response = client.post(
                _endpoint("/audio/speech", base),
                headers=_headers(key),
                json=payload,
            )
            response.raise_for_status()
            audio = response.content
    except AppError:
        raise
    except httpx.HTTPError:
        raise AppError(ErrorCode.INTERNAL_ERROR, "语音合成请求失败", status_code=502) from None
    if not audio:
        raise AppError(ErrorCode.INTERNAL_ERROR, "语音合成 provider 返回空内容", status_code=502)
    return audio, _TTS_FORMATS[fmt]


def media_type(fmt: str) -> str:
    return _MEDIA_TYPES.get((fmt or "mp3").strip().lower(), "application/octet-stream")
