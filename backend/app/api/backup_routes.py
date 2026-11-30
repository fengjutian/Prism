"""备份与恢复：导出租户数据、导入备份。"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.schemas.dto import ErrorEnvelope
from app.services.audit import AuditService
from app.services.backup import export_tenant, import_payload

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    413: {"model": ErrorEnvelope, "description": "备份文件过大"},
    422: {"model": ErrorEnvelope, "description": "备份格式或版本不支持"},
}

router = APIRouter(prefix="/api/v1", tags=["backup"], dependencies=[Depends(get_principal)])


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

    result = import_payload(db, payload)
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
