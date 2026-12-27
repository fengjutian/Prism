"""备份与恢复：导出租户数据、导入备份。"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import count_rows, get_or_404
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import BackupRun, now_utc
from app.schemas.dto import ErrorEnvelope
from app.services.audit.service import AuditService
from app.services.backup.scheduler import (
    STATUS_FAILED,
    TRIGGER_MANUAL,
    perform_backup,
)
from app.services.backup.service import export_tenant, import_payload
from app.services.backup.store import as_utc, list_backup_keys
from app.services.scheduling.cron import CronError, next_run_expression
from app.services.storage import get_storage_backend

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    413: {"model": ErrorEnvelope, "description": "备份文件过大"},
    422: {"model": ErrorEnvelope, "description": "备份格式或版本不支持"},
}

router = APIRouter(prefix="/api/v1", tags=["backup"], dependencies=[Depends(get_principal)])

# 自动备份 / 落盘备份这几个端点的错误契约（与上面手动导出的分开写，
# 免得改动既有端点在 OpenAPI 上的形状）。
_RUN_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
    500: {"model": ErrorEnvelope, "description": "备份失败"},
}

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


def _iso(value) -> str | None:
    """时间统一成 UTC 的 ISO 串。

    SQLite 读回来的是 naive datetime（存的是 UTC，读出来没有时区标记），
    直接序列化会丢时区，客户端会以为那是本地时间。
    """
    if value is None:
        return None
    return as_utc(value).isoformat()


def _run_read(run: BackupRun) -> dict:
    """一条备份执行记录的对外形状。"""
    return {
        "id": run.id,
        "tenant_id": run.tenant_id,
        "trigger": run.trigger,
        "status": run.status,
        "storage_key": run.storage_key,
        "size_bytes": run.size_bytes,
        "error": run.error,
        "attempts": run.attempts,
        "created_at": _iso(run.created_at),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
    }


@router.get("/backup/export", responses=_ERRORS)
def export_backup(
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """导出租户的配置与数据（不含密钥、运行记录、审计）。"""
    payload = export_tenant(db)
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    AuditService(db).record(
        action="backup.export",
        actor=principal_actor(principal),
        resource=f"tenant:{payload['tenant_id']}",
        decision="allow",
        reason="导出备份",
        detail={"counts": payload["counts"]},
    )
    db.commit()

    filename = f"backup-{payload['tenant_id']}-{payload['exported_at'][:10]}.json"
    return Response(
        content=body,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/backup/import", status_code=status.HTTP_200_OK, responses=_ERRORS)
async def import_backup(
    request: Request,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """导入备份（merge 语义：新建实体、同名技能/工具跳过，不覆盖现有数据）。"""
    raw = await request.body()
    if not raw:
        raise AppError(ErrorCode.VALIDATION_ERROR, "请求体为空", status_code=422)
    if len(raw) > settings.backup_max_bytes:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"备份文件超过上限（{settings.backup_max_bytes // 1024 // 1024} MB）",
            status_code=413,
        )

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "备份不是合法 JSON", status_code=422) from exc

    result = await import_payload(db, payload)
    AuditService(db).record(
        action="backup.import",
        actor=principal_actor(principal),
        resource="tenant:import",
        decision="allow",
        reason="导入备份",
        detail={"created": result["created"], "skipped": result["skipped"]},
    )
    db.commit()
    return result


# ---------------------------------------------------------------------------
# 落盘备份（可指到远端 WebDAV）
# ---------------------------------------------------------------------------


@router.post("/backup/snapshot", responses=_RUN_ERRORS)
def create_backup_snapshot(
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """立刻把当前租户的数据备份到存储后端（本地目录或远端 WebDAV）。

    与 `/backup/export` 的区别：export 把 JSON 塞进响应体（人拿走），
    snapshot 把它**落到存储后端**（机器留存，可指向远端）。
    """
    run = perform_backup(
        db,
        principal.tenant_id,
        trigger=TRIGGER_MANUAL,
        actor=principal_actor(principal),
    )
    if run.status == STATUS_FAILED:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"备份失败：{run.error}"[:500],
            status_code=500,
        )
    return _run_read(run)


@router.get("/backup/runs", responses=_RUN_ERRORS)
def list_backup_runs(
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出当前租户的备份执行记录（新的在前）。

    失败的备份也在列表里——备份失败必须看得见。
    """
    tenant_id = principal.tenant_id
    total = count_rows(db, BackupRun, BackupRun.tenant_id == tenant_id)
    items = db.scalars(
        select(BackupRun)
        .where(BackupRun.tenant_id == tenant_id)
        .order_by(BackupRun.created_at.desc(), BackupRun.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "items": [_run_read(row) for row in items],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/backup/runs/{run_id}", responses=_RUN_ERRORS)
def get_backup_run(
    run_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """读取一条备份执行记录；别的租户的记录一律 404。"""
    return _run_read(get_or_404(db, BackupRun, run_id, "Backup run"))


@router.get("/backup/files", responses=_RUN_ERRORS)
def list_backup_files(
    principal: Principal = Depends(require_permission(READ)),
):
    """列出存储后端里当前租户的备份对象（只给 key，不回传内容）。"""
    backend = get_storage_backend()
    keys = list_backup_keys(backend, principal.tenant_id)
    return {"items": [{"key": key} for key in keys], "total": len(keys)}


@router.get("/backup/schedule", responses=_RUN_ERRORS)
def read_backup_schedule(
    _principal: Principal = Depends(require_permission(READ)),
):
    """自动备份的当前状态（只读）。

    **调度参数只来自环境变量**（`BACKUP_SCHEDULE_*`）：cron 是**进程级**的，
    不由某个租户决定——租户级覆盖会让「同一台机器上的两套排期」互相打架。
    界面因此只展示状态，不提供写入；要改排期就改 `.env` 并重启。

    `next_run_at` 是下一次命中的时间（UTC）；表达式非法时为 `null`，
    同时 `cron_valid=false`——让界面能明确提示「排期不生效」，而不是安静地不跑。
    """
    enabled = bool(settings.backup_schedule_enabled)
    expression = (settings.backup_schedule_cron or "").strip()
    next_run_at = None
    cron_valid = True
    if expression:
        try:
            next_run_at = next_run_expression(expression, now_utc())
        except CronError:
            cron_valid = False
    return {
        "enabled": enabled,
        "cron": expression,
        "cron_valid": cron_valid,
        "next_run_at": _iso(next_run_at),
        "retention": settings.backup_retention,
        "tick_seconds": settings.backup_schedule_tick_seconds,
        "storage_backend": settings.storage_backend,
        "remote": (settings.storage_backend or "").strip() != "local",
    }
