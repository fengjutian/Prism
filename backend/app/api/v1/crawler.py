"""网页爬虫页面：创建任务、查看进度与文件、取消。

抓取本身在 ``scripts/crawl_site.py``；这里只做权限、参数校验、子进程管理和
受控目录下的文件读取。输出目录不接受用户输入，固定为
``CRAWLER_DATA_DIR/<tenant>/<job_id>``。
"""

from __future__ import annotations

import ipaddress
from pathlib import PurePosixPath
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.v1.knowledge.common import _ERRORS, DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import CrawlJob
from app.schemas.crawler_dto import (
    CrawlFileRead,
    CrawlJobCreate,
    CrawlJobDetail,
    CrawlJobRead,
    CrawlPageRead,
)
from app.schemas.dto import Page
from app.services.audit.service import AuditService
from app.services.crawler import runner

router = APIRouter(prefix="/api/v1", tags=["crawler"], dependencies=[Depends(get_principal)])


def _enabled() -> None:
    if not settings.crawler_enabled:
        raise AppError(ErrorCode.NOT_FOUND, "网页爬虫未启用", status_code=404)


def _get_job(db: Session, job_id: str) -> CrawlJob:
    job = db.get(CrawlJob, job_id)
    if job is None:
        raise AppError(ErrorCode.NOT_FOUND, "抓取任务不存在", status_code=404)
    return job


def _validate_urls(raw_urls: list[str]) -> list[str]:
    seen: set[str] = set()
    urls: list[str] = []
    for raw in raw_urls:
        value = (raw or "").strip()
        if not value or value in seen:
            continue
        if len(value) > 2048:
            raise AppError(ErrorCode.VALIDATION_ERROR, "URL 过长（最多 2048 字符）", status_code=422)
        parsed = urlparse(value)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            raise AppError(ErrorCode.VALIDATION_ERROR, "只支持 http/https URL", status_code=422)
        if parsed.username or parsed.password:
            raise AppError(ErrorCode.VALIDATION_ERROR, "URL 不允许包含用户名/密码", status_code=422)
        host = parsed.hostname.lower().rstrip(".")
        if not settings.crawler_allow_private:
            if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
                raise AppError(ErrorCode.VALIDATION_ERROR, "不允许抓取本机地址", status_code=422)
            try:
                address = ipaddress.ip_address(host)
            except ValueError:
                address = None
            if address is not None and not address.is_global:
                raise AppError(ErrorCode.VALIDATION_ERROR, "不允许抓取私网/环回地址", status_code=422)
        seen.add(value)
        urls.append(value)
    if not urls:
        raise AppError(ErrorCode.VALIDATION_ERROR, "至少提供一个 URL", status_code=422)
    return urls


def _read(job: CrawlJob, *, detail: bool = False) -> CrawlJobRead | CrawlJobDetail:
    saved, failed, skipped = runner.read_counts(job)
    base = CrawlJobRead(
        id=job.id,
        status=job.status,
        seed_urls=list(job.seed_urls or []),
        max_depth=job.max_depth,
        max_pages=job.max_pages,
        delay_seconds=job.delay_seconds,
        same_origin=job.same_origin,
        respect_robots=job.respect_robots,
        output_dir=job.output_dir,
        saved_count=saved,
        failed_count=failed,
        skipped_count=skipped,
        returncode=job.returncode,
        error=job.error or "",
        created_by=job.created_by,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )
    if not detail:
        return base
    return CrawlJobDetail(
        **base.model_dump(),
        log_tail=runner.read_log(job),
        files=[CrawlFileRead.model_validate(item) for item in runner.list_files(job)],
        pages=[CrawlPageRead.model_validate(item) for item in runner.read_pages(job)],
    )


@router.post(
    "/crawler/jobs",
    response_model=CrawlJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ERRORS,
)
async def create_crawl_job(
    payload: CrawlJobCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    _enabled()
    try:
        runner.ensure_available()
    except RuntimeError as exc:
        raise AppError(ErrorCode.INTERNAL_ERROR, str(exc), status_code=503) from exc
    urls = _validate_urls(payload.urls)
    if payload.max_depth > settings.crawler_max_depth:
        raise AppError(ErrorCode.VALIDATION_ERROR, "深度超过部署上限", status_code=422)
    if payload.max_pages > settings.crawler_max_pages:
        raise AppError(ErrorCode.VALIDATION_ERROR, "页数超过部署上限", status_code=422)

    active = (
        db.scalar(select(func.count()).select_from(CrawlJob).where(CrawlJob.status.in_(("queued", "running"))))
        or 0
    )
    if active >= settings.crawler_max_active_jobs:
        raise AppError(ErrorCode.RATE_LIMITED, "同时运行的抓取任务过多，请稍后再试", status_code=429)

    job_id = str(uuid4())
    job = CrawlJob(
        id=job_id,
        tenant_id=principal.tenant_id,
        status=runner.STATUS_QUEUED,
        seed_urls=urls,
        max_depth=payload.max_depth,
        max_pages=payload.max_pages,
        delay_seconds=payload.delay_seconds,
        same_origin=payload.same_origin,
        respect_robots=payload.respect_robots,
        output_dir=f"{principal.tenant_id}/{job_id}",
        created_by=principal_actor(principal),
    )
    db.add(job)
    db.flush()
    AuditService(db).record(
        action="crawler.job.create",
        actor=principal_actor(principal),
        resource=f"crawl_job:{job.id}",
        decision="allow",
        reason="创建网页抓取任务",
        detail={
            "seed_hosts": [urlparse(url).hostname for url in urls],
            "max_depth": job.max_depth,
            "max_pages": job.max_pages,
        },
    )
    db.commit()
    db.refresh(job)
    runner.start_job(job.id)
    return _read(job)


@router.get("/crawler/jobs", response_model=Page[CrawlJobRead], responses=_ERRORS)
def list_crawl_jobs(
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _enabled()
    total = db.scalar(select(func.count()).select_from(CrawlJob)) or 0
    jobs = db.scalars(
        select(CrawlJob).order_by(CrawlJob.created_at.desc(), CrawlJob.id).limit(limit).offset(offset)
    ).all()
    return Page[CrawlJobRead](
        items=[_read(job) for job in jobs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/crawler/jobs/{job_id}", response_model=CrawlJobDetail, responses=_ERRORS)
def get_crawl_job(
    job_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _enabled()
    return _read(_get_job(db, job_id), detail=True)


@router.post("/crawler/jobs/{job_id}/cancel", response_model=CrawlJobRead, responses=_ERRORS)
def cancel_crawl_job(
    job_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    _enabled()
    job = _get_job(db, job_id)
    if job.status in (runner.STATUS_SUCCEEDED, runner.STATUS_FAILED, runner.STATUS_CANCELLED):
        return _read(job)
    job.cancel_requested = True
    if job.status == runner.STATUS_QUEUED:
        job.status = runner.STATUS_CANCELLED
        job.error = "已取消"
    db.flush()
    AuditService(db).record(
        action="crawler.job.cancel",
        actor=principal_actor(principal),
        resource=f"crawl_job:{job.id}",
        decision="allow",
        reason="取消网页抓取任务",
        detail={"seed_hosts": [urlparse(url).hostname for url in (job.seed_urls or [])]},
    )
    db.commit()
    runner.terminate(job.id)
    db.refresh(job)
    return _read(job)


@router.get("/crawler/jobs/{job_id}/files", response_model=list[CrawlFileRead], responses=_ERRORS)
def list_crawl_files(
    job_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _enabled()
    return [CrawlFileRead.model_validate(item) for item in runner.list_files(_get_job(db, job_id))]


@router.get("/crawler/jobs/{job_id}/files/{path:path}", responses=_ERRORS)
def download_crawl_file(
    job_id: str,
    path: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _enabled()
    job = _get_job(db, job_id)
    try:
        target = runner.resolve_file(job, path)
    except FileNotFoundError as exc:
        raise AppError(ErrorCode.NOT_FOUND, "文件不存在", status_code=404) from exc
    suffix = PurePosixPath(path).suffix or ""
    return FileResponse(
        target,
        media_type="application/octet-stream",
        filename=target.name or f"crawl{suffix}",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )
