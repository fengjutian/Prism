"""Secret 管理接口。

只暴露**元数据**：名称、版本、更新时间。明文写进去就再也不出来——
工具调用时在服务端解密，审计只记「用了哪个名称」。

设计文档：docs/features/governance/secrets.md
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_SECRETS, Principal
from app.db.session import get_db
from app.models.entities import Secret
from app.schemas.dto import ErrorEnvelope, SecretCreate, SecretRead
from app.services.audit.service import AuditService
from app.services.governance import secrets as secret_service

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    503: {"model": ErrorEnvelope, "description": "未配置 SECRETS_KEY"},
}

router = APIRouter(prefix="/api/v1", tags=["secrets"], dependencies=[Depends(get_principal)])


@router.get("/secrets", response_model=list[SecretRead], responses=_ERRORS, summary="列出 secret（只有元数据）")
def list_secrets(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """**永远不返回明文**。读得到名称，不等于拿得到值。"""
    return secret_service.list_secrets(db)


@router.post(
    "/secrets",
    response_model=SecretRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
    summary="创建或轮换 secret",
)
def upsert_secret(
    payload: SecretCreate,
    principal: Principal = Depends(require_permission(WRITE_SECRETS)),
    db: Session = Depends(get_db),
):
    """同名再写一次就是轮换：不产生新行，`key_version` +1。

    未配置 `SECRETS_KEY` 时返回 503——不降级成明文存储。
    """
    existing = secret_service.get_by_name(db, payload.name)
    record = secret_service.upsert_secret(
        db,
        name=payload.name,
        value=payload.value,
        actor=principal_actor(principal),
    )
    AuditService(db).record(
        action="secret.rotated" if existing else "secret.created",
        actor=principal_actor(principal),
        resource=f"secret:{payload.name}",
        decision="allow",
        reason="轮换" if existing else "创建",
        # 值永远不进审计，连长度都不记
        detail={"name": payload.name, "key_version": record.key_version},
    )
    db.commit()
    db.refresh(record)
    return record


@router.delete(
    "/secrets/{secret_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
    summary="删除 secret",
)
def delete_secret(
    secret_id: str,
    principal: Principal = Depends(require_permission(WRITE_SECRETS)),
    db: Session = Depends(get_db),
):
    record = db.get(Secret, secret_id)
    if record is None:
        raise AppError(ErrorCode.NOT_FOUND, "secret 不存在", status_code=404)
    name = record.name
    secret_service.delete_secret(db, secret_id)
    AuditService(db).record(
        action="secret.deleted",
        actor=principal_actor(principal),
        resource=f"secret:{name}",
        decision="allow",
        reason="删除",
        detail={"name": name},
    )
    db.commit()
    return None
