"""HTTP provider contract for asynchronous video generation.

The provider implements two endpoints:

    POST {base}/videos/generations                    -> {"id": "..."}
    GET  {base}/videos/generations/{provider_job_id}  -> {"status": "...", "b64_json": "..."}

Only ``b64_json`` video payloads are accepted; the backend never follows a provider URL.
"""

from __future__ import annotations

import base64
import binascii
from urllib.parse import quote, urlsplit

import httpx

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

_STATES = {
    "queued": "queued",
    "pending": "queued",
    "submitted": "queued",
    "running": "running",
    "in_progress": "running",
    "processing": "running",
    "completed": "succeeded",
    "succeeded": "succeeded",
    "success": "succeeded",
    "failed": "failed",
    "error": "failed",
    "cancelled": "failed",
    "canceled": "failed",
}


def configured() -> bool:
    return bool(
        settings.media_video_base_url.strip()
        and settings.media_video_api_key.strip()
        and settings.media_video_model.strip()
    )


def _base_url() -> str:
    base = settings.media_video_base_url.strip().rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.query or parsed.fragment:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "视频生成服务地址无效，请检查 MEDIA_VIDEO_BASE_URL",
            status_code=503,
        )
    return base


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.media_video_api_key.strip()}"}


def _client(transport: httpx.BaseTransport | None) -> httpx.Client:
    return httpx.Client(
        timeout=settings.media_video_timeout_seconds,
        follow_redirects=False,
        transport=transport,
    )


def submit_video(
    prompt: str, *, model: str | None = None, transport: httpx.BaseTransport | None = None
) -> str:
    if not configured():
        raise AppError(ErrorCode.INTERNAL_ERROR, "视频生成 provider 未配置", status_code=503)
    payload = {
        "model": (model or settings.media_video_model).strip(),
        "prompt": prompt.strip(),
    }
    try:
        with _client(transport) as client:
            response = client.post(f"{_base_url()}/videos/generations", headers=_headers(), json=payload)
            response.raise_for_status()
            body = response.json()
    except AppError:
        raise
    except (httpx.HTTPError, ValueError, TypeError):
        raise AppError(ErrorCode.INTERNAL_ERROR, "视频生成任务提交失败或返回格式无效", status_code=502) from None
    job_id = body.get("id") or body.get("job_id") if isinstance(body, dict) else None
    if not isinstance(job_id, str) or not job_id.strip():
        raise AppError(ErrorCode.INTERNAL_ERROR, "视频生成 provider 未返回任务 id", status_code=502)
    return job_id.strip()


def poll_video(provider_job_id: str, *, transport: httpx.BaseTransport | None = None) -> dict:
    try:
        with _client(transport) as client:
            response = client.get(
                f"{_base_url()}/videos/generations/{quote(provider_job_id, safe='')}",
                headers=_headers(),
            )
            response.raise_for_status()
            body = response.json()
    except (httpx.HTTPError, ValueError, TypeError):
        raise AppError(ErrorCode.INTERNAL_ERROR, "视频生成任务状态查询失败", status_code=502) from None
    if not isinstance(body, dict):
        raise AppError(ErrorCode.INTERNAL_ERROR, "视频生成任务状态返回格式无效", status_code=502)
    raw_status = str(body.get("status") or "").strip().lower()
    status = _STATES.get(raw_status, "running")
    result: dict = {"status": status, "error": str(body.get("error") or "")}
    if status == "succeeded":
        raw = body.get("b64_json")
        if not isinstance(raw, str) or not raw:
            raise AppError(ErrorCode.INTERNAL_ERROR, "视频生成 provider 未返回 b64_json", status_code=502)
        try:
            video = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            raise AppError(
                ErrorCode.INTERNAL_ERROR, "视频生成 provider 返回的视频编码无效", status_code=502
            ) from None
        if not video:
            raise AppError(ErrorCode.INTERNAL_ERROR, "视频生成 provider 返回了空视频", status_code=502)
        result["video"] = video
        raw_duration = body.get("duration", body.get("duration_seconds"))
        if isinstance(raw_duration, int | float) and raw_duration > 0:
            result["duration_seconds"] = float(raw_duration)
    return result
