"""Media job status API (video generation polling)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.db.session import get_db
from app.models.entities import MediaJob

router = APIRouter(prefix="/api/v1", tags=["media"], dependencies=[Depends(get_principal)])


@router.get("/media/jobs/{job_id}")
def read_media_job(
    job_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    job = db.scalar(select(MediaJob).where(MediaJob.id == job_id, MediaJob.kind == "video"))
    if job is None:
        raise AppError(ErrorCode.NOT_FOUND, "Media job not found", status_code=404)
    return {
        "job_id": job.id,
        "status": job.status,
        "artifact_id": job.artifact_id,
        "error": job.error,
        "result": job.result or {},
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }
