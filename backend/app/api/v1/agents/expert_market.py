"""专家市场接口：发布、列表、详情、安装、卸载。

发布只允许租户 admin / 平台超管（`write:agents` + admin 角色）；
安装/卸载是租户 admin 的动作，卸载只删「没被用户改过」的资源。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.schemas.dto import ErrorEnvelope
from app.schemas.expert_market_dto import (
    ExpertInstallRequest,
    ExpertInstallResult,
    ExpertPackageDetail,
    ExpertPackageRead,
    ExpertPublishResult,
    ExpertUninstallResult,
    ExpertVersionRead,
)
from app.services.agents.catalog import expert_market
from app.services.audit.service import AuditService

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "专家包不存在"},
    409: {"model": ErrorEnvelope, "description": "版本冲突 / 已安装 / 资源同名"},
    413: {"model": ErrorEnvelope, "description": "包过大"},
    422: {"model": ErrorEnvelope, "description": "包内容非法"},
}

router = APIRouter(prefix="/api/v1", tags=["expert-market"], dependencies=[Depends(get_principal)])


def _require_publisher(principal: Principal) -> None:
    if principal.role != "admin" and not principal.platform_admin:
        raise AppError(ErrorCode.FORBIDDEN, "只有租户管理员可以发布专家包", status_code=403)


def _package_read(row: dict) -> ExpertPackageRead:
    return ExpertPackageRead(**row)


@router.post(
    "/expert-packages/publish",
    response_model=ExpertPublishResult,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
async def publish_package(
    file: UploadFile = File(...),
    signature: str | None = Form(default=None),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    _require_publisher(principal)
    raw = await file.read()
    if not raw:
        raise AppError(ErrorCode.VALIDATION_ERROR, "专家包内容为空", status_code=422)
    package, version = expert_market.publish(db, raw, uploaded_by=principal_actor(principal), signature=signature)
    AuditService(db).record(
        action="expert.publish",
        actor=principal_actor(principal),
        resource=f"expert:{package.name}",
        decision="allow",
        reason="发布专家包",
        detail={"version": version.version, "sha256": version.sha256, "signed": version.signed},
    )
    db.commit()
    return ExpertPublishResult(
        name=package.name,
        version=version.version,
        sha256=version.sha256,
        signed=version.signed,
        package_id=package.id,
        version_id=version.id,
    )


@router.get("/expert-packages", response_model=list[ExpertPackageRead], responses=_ERRORS)
def list_packages(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return [_package_read(row) for row in expert_market.list_packages(db)]


@router.get(
    "/expert-packages/{name}",
    response_model=ExpertPackageDetail,
    responses=_ERRORS,
)
def package_detail(
    name: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    package, versions = expert_market.get_package(db, name)
    summaries = expert_market.list_packages(db)
    summary = next((row for row in summaries if row["id"] == package.id), None)
    if summary is None:  # pragma: no cover - 同一事务里必然能找到
        raise AppError(ErrorCode.NOT_FOUND, "专家包不存在", status_code=404)
    return ExpertPackageDetail(
        package=_package_read(summary),
        versions=[
            ExpertVersionRead(
                version=row.version,
                sha256=row.sha256,
                size_bytes=row.size_bytes,
                signed=row.signed,
                created_at=row.created_at,
            )
            for row in versions
        ],
    )


@router.post(
    "/expert-packages/{name}/install",
    response_model=ExpertInstallResult,
    responses=_ERRORS,
)
def install_package(
    name: str,
    payload: ExpertInstallRequest,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    _require_publisher(principal)
    result = expert_market.install(db, name, version=payload.version, installed_by=principal_actor(principal))
    AuditService(db).record(
        action="expert.install",
        actor=principal_actor(principal),
        resource=f"expert:{name}",
        decision="allow",
        reason="安装专家包",
        detail={"version": result["version"], "agents": result["agents"], "skills": result["skills"]},
    )
    db.commit()
    return ExpertInstallResult(**result)


@router.post(
    "/expert-packages/{name}/upgrade",
    response_model=ExpertInstallResult,
    responses=_ERRORS,
)
def upgrade_package(
    name: str,
    payload: ExpertInstallRequest,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    _require_publisher(principal)
    result = expert_market.upgrade(db, name, version=payload.version)
    AuditService(db).record(
        action="expert.upgrade",
        actor=principal_actor(principal),
        resource=f"expert:{name}",
        decision="allow",
        reason="升级专家包",
        detail={"version": result["version"], "installation_id": result["installation_id"]},
    )
    db.commit()
    return ExpertInstallResult(**result)


@router.post(
    "/expert-packages/{name}/uninstall",
    response_model=ExpertUninstallResult,
    responses=_ERRORS,
)
def uninstall_package(
    name: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    _require_publisher(principal)
    result = expert_market.uninstall(db, name)
    AuditService(db).record(
        action="expert.uninstall",
        actor=principal_actor(principal),
        resource=f"expert:{name}",
        decision="allow",
        reason="卸载专家包",
        detail={"deleted": len(result["deleted"]), "skipped": len(result["skipped"])},
    )
    db.commit()
    return ExpertUninstallResult(**result)
