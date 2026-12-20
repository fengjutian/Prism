"""OpenAI-compatible speech generation."""

from __future__ import annotations

from urllib.parse import urlsplit

import httpx

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

_ALLOWED_FORMATS = {
    "mp3": ".mp3",
    "wav": ".wav",
    "opus": ".opus",
    "aac": ".aac",
    "flac": ".flac",
}


def configured() -> bool:
    return bool(
        settings.media_audio_base_url.strip()
        and settings.media_audio_api_key.strip()
        and settings.media_audio_model.strip()
    )


def _endpoint() -> str:
    base = settings.media_audio_base_url.strip().rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.query or parsed.fragment:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "音频生成服务地址无效，请检查 MEDIA_AUDIO_BASE_URL",
            status_code=503,
        )
    return f"{base}/audio/speech"


def generate_audio(
    text: str,
    *,
    voice: str = "",
    response_format: str = "mp3",
    transport: httpx.BaseTransport | None = None,
) -> tuple[bytes, str]:
    if not configured():
        raise AppError(ErrorCode.INTERNAL_ERROR, "音频生成 provider 未配置", status_code=503)
    if not text.strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "text 不能为空", status_code=422)
    fmt = (response_format or "mp3").strip().lower()
    if fmt not in _ALLOWED_FORMATS:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"不支持的音频格式：{fmt}", status_code=422)
    chosen_voice = (voice or settings.media_audio_voice).strip() or "alloy"
    headers = {"Authorization": f"Bearer {settings.media_audio_api_key.strip()}"}
    payload = {
        "model": settings.media_audio_model.strip(),
        "input": text.strip(),
        "voice": chosen_voice,
        "response_format": fmt,
    }
    try:
        with httpx.Client(
            timeout=settings.media_audio_timeout_seconds,
            follow_redirects=False,
            transport=transport,
        ) as client:
            response = client.post(_endpoint(), headers=headers, json=payload)
            response.raise_for_status()
            audio = response.content
    except AppError:
        raise
    except httpx.HTTPError:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "音频生成请求失败",
            status_code=502,
        ) from None
    if not audio:
        raise AppError(ErrorCode.INTERNAL_ERROR, "音频生成 provider 返回空内容", status_code=502)
    if len(audio) > settings.media_audio_max_bytes:
        raise AppError(ErrorCode.VALIDATION_ERROR, "生成的音频超过体积上限", status_code=413)
    return audio, _ALLOWED_FORMATS[fmt]
