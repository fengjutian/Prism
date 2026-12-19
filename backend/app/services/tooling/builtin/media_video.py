"""Async video-generation tools backed by MediaJob."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import MediaJob, ToolDefinition
from app.services.governance import sensitivity
from app.services.media import video_provider
from app.services.media.video_jobs import create_job

MEDIA_VIDEO_TOOL = "media.generate_video"
MEDIA_VIDEO_STATUS_TOOL = "media.video_status"

MEDIA_VIDEO_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "prompt": {"type": "string", "minLength": 1, "maxLength": 4000},
    },
    "required": ["prompt"],
    "additionalProperties": False,
}

MEDIA_VIDEO_STATUS_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {"job_id": {"type": "string", "minLength": 1, "maxLength": 64}},
    "required": ["job_id"],
    "additionalProperties": False,
}


def ensure_media_video_tools(db: Session) -> list[str]:
    if not video_provider.configured():
        return []
    registered: list[str] = []
    for name, description, schema, read_only, timeout in (
        (
            MEDIA_VIDEO_TOOL,
            "提交异步视频生成任务，立即返回 job_id；随后用 media.video_status 轮询。"
            "完成后 artifact_id 指向可交付的视频产物。",
            MEDIA_VIDEO_SCHEMA,
            False,
            30.0,
        ),
        (
            MEDIA_VIDEO_STATUS_TOOL,
            "查询 media.generate_video 的任务状态；成功后返回 artifact_id。",
            MEDIA_VIDEO_STATUS_SCHEMA,
            True,
            10.0,
        ),
    ):
        if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == name)):
            continue
        db.add(
            ToolDefinition(
                name=name,
                description=description,
                input_schema=schema,
                execution_type="builtin",
                enabled=True,
                read_only=read_only,
                timeout_seconds=timeout,
            )
        )
        registered.append(name)
    if registered:
        db.flush()
    return registered


def run_media_generate_video(
    db: Session,
    arguments: dict[str, object],
    *,
    run_id: str | None,
    invocation_id: str | None,
    agent_id: str | None,
    conversation_id: str | None,
) -> dict[str, object]:
    prompt = str(arguments.get("prompt") or "").strip()
    if not prompt:
        raise AppError(ErrorCode.VALIDATION_ERROR, "prompt 不能为空", status_code=422)
    job = create_job(
        db,
        prompt=prompt,
        model=settings.media_video_model.strip(),
        run_id=run_id,
        agent_id=agent_id,
        conversation_id=conversation_id,
        invocation_id=invocation_id,
        sensitivity_level=sensitivity.run_level(),
    )
    return {
        "job_id": job.id,
        "status": job.status,
        "poll_with": MEDIA_VIDEO_STATUS_TOOL,
        "hint": "任务已提交；用 media.video_status 轮询 job_id，完成后返回 artifact_id。",
    }


def run_media_video_status(db: Session, arguments: dict[str, object]) -> dict[str, object]:
    job_id = str(arguments.get("job_id") or "").strip()
    if not job_id:
        raise AppError(ErrorCode.VALIDATION_ERROR, "job_id 不能为空", status_code=422)
    job = db.scalar(
        select(MediaJob).where(MediaJob.id == job_id, MediaJob.kind == "video")
    )
    if job is None:
        raise AppError(ErrorCode.NOT_FOUND, "视频任务不存在或无权限访问", status_code=404)
    return {
        "job_id": job.id,
        "status": job.status,
        "artifact_id": job.artifact_id,
        "error": job.error,
        "result": job.result or {},
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }
