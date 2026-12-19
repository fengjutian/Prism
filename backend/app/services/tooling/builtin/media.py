"""Backend media tools: generated images are persisted as artifacts."""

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
from app.services.media.image import configured, generate_image

MEDIA_IMAGE_TOOL = "media.generate_image"

MEDIA_IMAGE_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "prompt": {"type": "string", "minLength": 1, "maxLength": 4000},
        "size": {
            "type": "string",
            "enum": ["1024x1024", "1536x1024", "1024x1536"],
            "default": "1024x1024",
        },
    },
    "required": ["prompt"],
    "additionalProperties": False,
}


def ensure_media_tools(db: Session) -> list[str]:
    """Register media tools only when their provider is configured."""
    if not configured():
        return []
    existing = db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == MEDIA_IMAGE_TOOL))
    if existing is not None:
        return []
    db.add(
        ToolDefinition(
            name=MEDIA_IMAGE_TOOL,
            description=(
                "调用已配置的图片生成 provider 生成一张图片并登记为产物。"
                "返回 artifact_id 后可用 send_file_to_user 交付；未配置 provider 时本工具不注册。"
            ),
            input_schema=MEDIA_IMAGE_SCHEMA,
            execution_type="builtin",
            enabled=True,
            read_only=False,
            timeout_seconds=float(settings.media_image_timeout_seconds),
        )
    )
    db.flush()
    return [MEDIA_IMAGE_TOOL]


async def run_media_image(
    db: Session,
    arguments: dict[str, object],
    *,
    run_id: str,
    invocation_id: str,
) -> dict[str, object]:
    prompt = str(arguments.get("prompt") or "").strip()
    size = str(arguments.get("size") or "1024x1024")
    if not prompt:
        raise AppError(ErrorCode.VALIDATION_ERROR, "prompt 不能为空", status_code=422)
    image, suffix = await asyncio.to_thread(generate_image, prompt, size=size)
    digest = hashlib.sha256(image).hexdigest()
    fd, raw_path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    path = Path(raw_path)
    try:
        path.write_bytes(image)
        rows = ArtifactStore(db).persist(
            invocation_id=invocation_id,
            run_id=run_id,
            tool_name=MEDIA_IMAGE_TOOL,
            artifacts=[
                CollectedArtifact(
                    relative_path=f"generated-{digest[:12]}{suffix}",
                    source=path,
                    size=len(image),
                    sha256=digest,
                )
            ],
        )
    finally:
        path.unlink(missing_ok=True)
    if not rows:
        raise AppError(ErrorCode.INTERNAL_ERROR, "生成的图片未能登记为产物", status_code=500)
    row = rows[0]
    return {
        "artifact_id": row.id,
        "path": row.path,
        "sha256": row.sha256,
        "size": row.size_bytes,
        "model": settings.media_image_model,
        "generated_at": datetime.now(UTC).isoformat(),
    }
