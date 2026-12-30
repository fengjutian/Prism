"""Backend media tools: generated images are persisted as artifacts."""

from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import ToolDefinition
from app.services.artifacts.service import ArtifactStore, CollectedArtifact
from app.services.media.image import configured, generate_image
from app.services.tooling.office.deck import deck_optics

MEDIA_IMAGE_TOOL = "media.generate_image"

MEDIA_IMAGE_PROPERTIES: dict[str, Any] = {
    "ppt_quality": {"type": "string", "enum": ["check", "retry_once"]},
    "prompt": {"type": "string", "minLength": 1, "maxLength": 4000},
    "size": {
        "type": "string",
        "enum": ["1024x1024", "1536x1024", "1024x1536"],
        "default": "1024x1024",
    },
}

MEDIA_IMAGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": MEDIA_IMAGE_PROPERTIES,
    "required": ["prompt"],
    "additionalProperties": False,
}


def ensure_media_tools(db: Session) -> list[str]:
    """Register media tools only when their provider is configured."""
    if not configured():
        return []
    existing = db.scalar(select(ToolDefinition).where(ToolDefinition.name == MEDIA_IMAGE_TOOL))
    if existing is not None:
        if existing.execution_type == "builtin" and "ppt_quality" not in (existing.input_schema or {}).get(
            "properties", {}
        ):
            schema = existing.input_schema or MEDIA_IMAGE_SCHEMA
            existing.input_schema = {
                **schema,
                "properties": {
                    **schema.get("properties", {}),
                    "ppt_quality": MEDIA_IMAGE_PROPERTIES["ppt_quality"],
                },
            }
            db.flush()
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
    mode = arguments.get("ppt_quality")
    checks = []
    limit = 2 if mode == "retry_once" and os.getenv("PRISM_PPT_IMAGE_RETRY") == "1" else 1
    for attempt in range(limit):
        request = (
            prompt
            if not attempt
            else prompt[:3800] + "\nUse clear subject separation, sharp details, strong contrast and no lettering."
        )
        image, suffix = await asyncio.to_thread(generate_image, request, size=size)
        if not mode:
            break
        try:
            info = await asyncio.to_thread(deck_optics.inspect_image, image)
            checks.append(info["issues"])
        except (ValueError, OSError, Image.DecompressionBombError):
            checks.append(["invalid_image"])
        if not checks[-1]:
            break
    else:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "配图未通过质量检查，请改用其他素材或原生图形。",
            status_code=422,
            details={"picture_checks": checks},
        )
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
        **({"picture_checks": checks} if checks else {}),
        "path": row.path,
        "sha256": row.sha256,
        "size": row.size_bytes,
        "model": settings.media_image_model,
        "generated_at": datetime.now(UTC).isoformat(),
    }
