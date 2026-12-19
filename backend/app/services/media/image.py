"""OpenAI-compatible image generation (base64 response only)."""

from __future__ import annotations

import base64
import binascii
from urllib.parse import urlsplit

import httpx

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

_MAX_IMAGE_BYTES = 20 * 1024 * 1024
_IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"RIFF", ".webp"),
)


def configured() -> bool:
    return bool(
        settings.media_image_base_url.strip()
        and settings.media_image_api_key.strip()
        and settings.media_image_model.strip()
    )


def _endpoint() -> str:
    base = settings.media_image_base_url.strip().rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.query or parsed.fragment:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "图片生成服务地址无效，请检查 MEDIA_IMAGE_BASE_URL",
            status_code=503,
        )
    return f"{base}/images/generations"


def _suffix(data: bytes) -> str:
    for signature, suffix in _IMAGE_SIGNATURES:
        if data.startswith(signature):
            return suffix
    return ""


def generate_image(
    prompt: str,
    *,
    size: str = "1024x1024",
    transport: httpx.BaseTransport | None = None,
) -> tuple[bytes, str]:
    """Return `(image_bytes, suffix)`; provider errors never echo the API key."""
    if not configured():
        raise AppError(ErrorCode.INTERNAL_ERROR, "图片生成 provider 未配置", status_code=503)
    if not prompt.strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "prompt 不能为空", status_code=422)
    headers = {"Authorization": f"Bearer {settings.media_image_api_key.strip()}"}
    payload = {
        "model": settings.media_image_model.strip(),
        "prompt": prompt.strip(),
        "size": size,
        "n": 1,
        "response_format": "b64_json",
    }
    try:
        with httpx.Client(
            timeout=settings.media_image_timeout_seconds,
            follow_redirects=False,
            transport=transport,
        ) as client:
            response = client.post(_endpoint(), headers=headers, json=payload)
            response.raise_for_status()
            body = response.json()
    except AppError:
        raise
    except (httpx.HTTPError, ValueError, TypeError):
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "图片生成请求失败或返回格式无效",
            status_code=502,
        ) from None

    data = body.get("data") if isinstance(body, dict) else None
    item = data[0] if isinstance(data, list) and data else None
    raw = item.get("b64_json") if isinstance(item, dict) else None
    if not isinstance(raw, str) or not raw:
        raise AppError(ErrorCode.INTERNAL_ERROR, "图片生成 provider 未返回 b64_json", status_code=502)
    try:
        image = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise AppError(ErrorCode.INTERNAL_ERROR, "图片生成 provider 返回的图片编码无效", status_code=502) from None
    suffix = _suffix(image)
    if not suffix:
        raise AppError(ErrorCode.INTERNAL_ERROR, "图片生成 provider 返回的不是受支持的图片格式", status_code=502)
    if len(image) > _MAX_IMAGE_BYTES:
        raise AppError(ErrorCode.VALIDATION_ERROR, "生成的图片超过体积上限", status_code=413)
    return image, suffix
