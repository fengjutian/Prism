"""Backend audio generation tool."""

from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import ToolDefinition
from app.services.artifacts.service import ArtifactStore, CollectedArtifact
from app.services.media.audio import configured, generate_audio

MEDIA_AUDIO_TOOL = "media.generate_audio"

MEDIA_AUDIO_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "text": {"type": "string", "minLength": 1, "maxLength": 4000},
        "voice": {"type": "string", "maxLength": 64},
        "format": {
            "type": "string",
            "enum": ["mp3", "wav", "opus", "aac", "flac"],
            "default": "mp3",
        },
    },
    "required": ["text"],
    "additionalProperties": False,
}


def ensure_media_audio_tools(db: Session) -> list[str]:
    if not configured():
        return []
    if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == MEDIA_AUDIO_TOOL)):
        return []
    db.add(
        ToolDefinition(
            name=MEDIA_AUDIO_TOOL,
            description=(
                "调用已配置的音频生成 provider 生成语音并登记为产物。"
                "返回 artifact_id 后可用 send_file_to_user 交付；未配置 provider 时本工具不注册。"
            ),
            input_schema=MEDIA_AUDIO_SCHEMA,
            execution_type="builtin",
            enabled=True,
            read_only=False,
            timeout_seconds=float(settings.media_audio_timeout_seconds),
        )
    )
    db.flush()
    return [MEDIA_AUDIO_TOOL]


async def run_media_audio(
    db: Session,
    arguments: dict[str, object],
    *,
    run_id: str,
    invocation_id: str,
) -> dict[str, object]:
    text = str(arguments.get("text") or "").strip()
    voice = str(arguments.get("voice") or "").strip()
    fmt = str(arguments.get("format") or "mp3").strip().lower()
    if not text:
        raise AppError(ErrorCode.VALIDATION_ERROR, "text 不能为空", status_code=422)
    audio, suffix = await asyncio.to_thread(
        generate_audio, text, voice=voice, response_format=fmt
    )
    digest = hashlib.sha256(audio).hexdigest()
    fd, raw_path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    path = Path(raw_path)
    try:
        path.write_bytes(audio)
        rows = ArtifactStore(db).persist(
            invocation_id=invocation_id,
            run_id=run_id,
            tool_name=MEDIA_AUDIO_TOOL,
            artifacts=[
                CollectedArtifact(
                    relative_path=f"generated-{digest[:12]}{suffix}",
                    source=path,
                    size=len(audio),
                    sha256=digest,
                )
            ],
        )
    finally:
        path.unlink(missing_ok=True)
    if not rows:
        raise AppError(ErrorCode.INTERNAL_ERROR, "生成的音频未能登记为产物", status_code=500)
    row = rows[0]
    return {
        "artifact_id": row.id,
        "path": row.path,
        "sha256": row.sha256,
        "size": row.size_bytes,
        "model": settings.media_audio_model,
        "voice": voice or settings.media_audio_voice,
        "format": fmt,
        "generated_at": datetime.now(UTC).isoformat(),
    }
