"""定时任务：按 cron 表达式周期性让 Agent 跑一次提示词。

路由只做 HTTP 适配；创建 / 更新 / 删除的领域逻辑在
`services/scheduling/jobs.py`，与 `cronjob.*` 工具共用同一份实现。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent, CronJob
from app.schemas.dto import CronJobCreate, CronJobRead, CronJobUpdate, ErrorEnvelope, Page, as_read
from app.services.audit.service import AuditService
from app.services.scheduling import jobs as cron_jobs
from app.services.scheduling.scheduler import run_job

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    422: {"model": ErrorEnvelope, "description": "cron 表达式或参数非法"},
}

router = APIRouter(prefix="/api/v1", tags=["cron"], dependencies=[Depends(get_principal)])


@router.post(
    "/agents/{agent_id}/cron",
    response_model=CronJobRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_cron_job(
    agent_id: str,
    payload: CronJobCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    get_or_404(db, Agent, agent_id, "Agent")
    return cron_jobs.create_job(
        db,
        agent_id=agent_id,
        name=payload.name,
        prompt=payload.prompt,
        schedule=payload.schedule,
        conversation_id=payload.conversation_id,
        enabled=payload.enabled,
        actor=principal_actor(principal),
    )


@router.get(
    "/agents/{agent_id}/cron",
    response_model=Page[CronJobRead],
    responses=_ERRORS,
)
def list_cron_jobs(
    agent_id: str,
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    get_or_404(db, Agent, agent_id, "Agent")
    items, total = cron_jobs.list_jobs(db, agent_id=agent_id, limit=limit, offset=offset)
    return Page[CronJobRead](items=as_read(CronJobRead, items), total=total, limit=limit, offset=offset)


@router.get("/cron/{job_id}", response_model=CronJobRead, responses=_ERRORS)
def get_cron_job(
    job_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return cron_jobs.get_job(db, job_id)


@router.patch("/cron/{job_id}", response_model=CronJobRead, responses=_ERRORS)
def update_cron_job(
    job_id: str,
    payload: CronJobUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    job = cron_jobs.get_job(db, job_id)
    return cron_jobs.update_job(
        db,
        job,
        name=payload.name,
        prompt=payload.prompt,
        schedule=payload.schedule,
        conversation_id=payload.conversation_id,
        enabled=payload.enabled,
        actor=principal_actor(principal),
    )


@router.delete("/cron/{job_id}", status_code=status.HTTP_204_NO_CONTENT, responses=_ERRORS)
def delete_cron_job(
    job_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    job = cron_jobs.get_job(db, job_id)
    cron_jobs.delete_job(db, job, actor=principal_actor(principal))
    return None


@router.post("/cron/{job_id}/run-now", response_model=CronJobRead, responses=_ERRORS)
async def run_cron_job_now(
    job_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """立即执行一次，不改变原有排期。"""
    job = get_or_404(db, CronJob, job_id, "Cron job")
    tenant_id = job.tenant_id
    AuditService(db).record(
        action="cron.run",
        actor=principal_actor(principal),
        resource=f"cron:{job.id}",
        decision="allow",
        reason="手动触发定时任务",
        detail={"agent_id": job.agent_id},
    )
    db.commit()

    await run_job(job_id, tenant_id=tenant_id)

    db.expire_all()
    return get_or_404(db, CronJob, job_id, "Cron job")
