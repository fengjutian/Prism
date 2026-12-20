"""Voice transcription tool backed by local artifacts."""

from __future__ import annotations

import asyncio
import mimetypes

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import ToolDefinition
from app.services import voice
from app.services.artifacts.service import ArtifactStore

VOICE_TRANSCRIBE_TOOL = "voice.transcribe"

VOICE_TRANSCRIBE_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "artifact_id": {"type": "string", "minLength": 1, "maxLength": 64},
        "language": {"type": "string", "maxLength": 32},
    },
    "required": ["artifact_id"],
    "additionalProperties": False,
}


def ensure_voice_tools(db: Session) -> list[str]:
    if not voice.stt_configured():
        return []
    if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == VOICE_TRANSCRIBE_TOOL)):
        return []
    db.add(
        ToolDefinition(
            name=VOICE_TRANSCRIBE_TOOL,
            description=(
                "把一个音频产物转写为文本。输入 artifact_id，返回 text；"
                "未配置语音 STT provider 时本工具不注册。"
            ),
            input_schema=VOICE_TRANSCRIBE_SCHEMA,
            execution_type="builtin",
            enabled=True,
            read_only=True,
            timeout_seconds=60.0,
        )
    )
    db.flush()
    return [VOICE_TRANSCRIBE_TOOL]


async def run_voice_transcribe(
    db: Session,
    arguments: dict[str, object],
) -> dict[str, object]:
    artifact_id = str(arguments.get("artifact_id") or "").strip()
    if not artifact_id:
        raise AppError(ErrorCode.VALIDATION_ERROR, "artifact_id 不能为空", status_code=422)
    path = ArtifactStore(db).resolve_input(artifact_id)
    if path is None or not path.is_file():
        raise AppError(ErrorCode.NOT_FOUND, "音频产物不存在", status_code=404)
    data = path.read_bytes()
    text = await asyncio.to_thread(
        voice.transcribe,
        data,
        filename=path.name,
        content_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
        language=str(arguments.get("language") or ""),
    )
    return {"text": text, "artifact_id": artifact_id, "model": settings.voice_stt_model}
