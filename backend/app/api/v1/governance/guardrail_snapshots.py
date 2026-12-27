"""治理端点：Prompt 防火墙的策略快照与策略模板。

从 `governance.py` 拆出来的——快照/模板的读写，和策略 CRUD 分开放。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.deps import principal_actor, require_permission, require_platform_admin
from app.api.helpers import get_or_404
from app.api.v1.governance.governance import _apply_documents, _normalize_documents, _snapshot_current
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import (
    GuardrailPolicy,
    GuardrailPolicySnapshot,
    GuardrailPolicyTemplate,
    GuardrailPolicyTemplateOverride,
    GuardrailPolicyTemplateVersion,
)
from app.schemas.dto import (
    GuardrailPolicySnapshotCreate,
    GuardrailPolicySnapshotDetail,
    GuardrailPolicySnapshotRead,
    GuardrailPolicyTemplateCreate,
    GuardrailPolicyTemplateOverrideRead,
    GuardrailPolicyTemplateOverrideUpdate,
    GuardrailPolicyTemplateRead,
    GuardrailPolicyTemplateUpdate,
    GuardrailPolicyTemplateVersionRead,
)
from app.services.audit.service import AuditService
from app.services.governance import policy_templates

router = APIRouter(prefix="/api/v1", tags=["governance"])


@router.get(
    "/guardrails/policy-snapshots",
    response_model=list[GuardrailPolicySnapshotRead],
)
def list_guardrail_policy_snapshots(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return db.scalars(select(GuardrailPolicySnapshot).order_by(GuardrailPolicySnapshot.version.desc())).all()


@router.post(
    "/guardrails/policy-snapshots",
    response_model=GuardrailPolicySnapshotRead,
    status_code=status.HTTP_201_CREATED,
)
def create_guardrail_policy_snapshot(
    payload: GuardrailPolicySnapshotCreate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    snapshot = _snapshot_current(db, principal, payload.note.strip())
    AuditService(db).record(
        action="guardrail.snapshot.create",
        actor=principal_actor(principal),
        resource=f"guardrail:snapshot:{snapshot.id}",
        decision="allow",
        reason="创建内容审核策略快照",
        detail={"version": snapshot.version, "policy_count": snapshot.policy_count},
    )
    db.commit()
    db.refresh(snapshot)
    return snapshot


@router.get(
    "/guardrails/policy-snapshots/{snapshot_id}",
    response_model=GuardrailPolicySnapshotDetail,
)
def get_guardrail_policy_snapshot(
    snapshot_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return get_or_404(db, GuardrailPolicySnapshot, snapshot_id, "GuardrailPolicySnapshot")


@router.post("/guardrails/policy-snapshots/{snapshot_id}/restore")
def restore_guardrail_policy_snapshot(
    snapshot_id: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    snapshot = get_or_404(db, GuardrailPolicySnapshot, snapshot_id, "GuardrailPolicySnapshot")
    docs = _normalize_documents(snapshot.payload)
    before = _snapshot_current(db, principal, "恢复前自动快照")
    created, updated = _apply_documents(db, principal, docs, replace=True)
    AuditService(db).record(
        action="guardrail.snapshot.restore",
        actor=principal_actor(principal),
        resource=f"guardrail:snapshot:{snapshot.id}",
        decision="allow",
        reason="恢复内容审核策略快照",
        detail={"version": snapshot.version, "created": created, "updated": updated},
    )
    db.commit()
    return {
        "restored": len(docs),
        "created": created,
        "updated": updated,
        "snapshot_version": before.version,
    }


@router.get("/guardrails/policy-templates", response_model=dict)
def list_guardrail_policy_templates(
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    policy_templates.ensure_builtin_templates(db)
    db.commit()
    templates = db.scalars(
        select(GuardrailPolicyTemplate).order_by(GuardrailPolicyTemplate.name.asc())
    ).all()
    overrides = {
        override.template_id: override
        for override in db.scalars(
            select(GuardrailPolicyTemplateOverride).where(
                GuardrailPolicyTemplateOverride.tenant_id == principal.tenant_id
            )
        ).all()
    }
    return {
        "templates": [
            policy_templates.template_payload(template, overrides.get(template.id))
            for template in templates
        ]
    }


@router.post(
    "/guardrails/policy-templates",
    response_model=GuardrailPolicyTemplateRead,
    status_code=status.HTTP_201_CREATED,
)
def create_guardrail_policy_template(
    payload: GuardrailPolicyTemplateCreate,
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    try:
        policies = policy_templates.normalize_template_policies(payload.policies)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    policy_templates.ensure_builtin_templates(db)
    template = policy_templates.create_template(
        db,
        name=payload.name,
        description=payload.description,
        policies=policies,
        enabled=payload.enabled,
        actor=principal_actor(principal),
    )
    AuditService(db).record(
        action="guardrail.template.create",
        actor=principal_actor(principal),
        resource=f"guardrail:template:{template.id}",
        decision="allow",
        reason="创建内容审核策略模板",
        detail={"name": template.name, "version": template.version},
    )
    db.commit()
    db.refresh(template)
    return policy_templates.template_payload(template)


@router.patch(
    "/guardrails/policy-templates/{template_id}",
    response_model=GuardrailPolicyTemplateRead,
)
def update_guardrail_policy_template(
    template_id: str,
    payload: GuardrailPolicyTemplateUpdate,
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    policy_templates.ensure_builtin_templates(db)
    template = db.get(GuardrailPolicyTemplate, template_id)
    if template is None:
        raise AppError(ErrorCode.NOT_FOUND, "策略模板不存在", status_code=404)
    data = payload.model_dump(exclude_unset=True)
    policies = None
    if "policies" in data:
        try:
            policies = policy_templates.normalize_template_policies(data["policies"])
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    template = policy_templates.update_template(
        db,
        template,
        name=data.get("name"),
        description=data.get("description"),
        policies=policies,
        enabled=data.get("enabled"),
        actor=principal_actor(principal),
    )
    AuditService(db).record(
        action="guardrail.template.update",
        actor=principal_actor(principal),
        resource=f"guardrail:template:{template.id}",
        decision="allow",
        reason="修改内容审核策略模板",
        detail={"fields": sorted(data), "version": template.version},
    )
    db.commit()
    db.refresh(template)
    return policy_templates.template_payload(template)


@router.delete("/guardrails/policy-templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_guardrail_policy_template(
    template_id: str,
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    policy_templates.ensure_builtin_templates(db)
    template = db.get(GuardrailPolicyTemplate, template_id)
    if template is None:
        raise AppError(ErrorCode.NOT_FOUND, "策略模板不存在", status_code=404)
    if template.is_builtin:
        raise AppError(ErrorCode.CONFLICT, "内置模板不能删除，请改为停用或编辑", status_code=409)
    db.execute(delete(GuardrailPolicyTemplateVersion).where(
        GuardrailPolicyTemplateVersion.template_id == template_id
    ))
    db.execute(delete(GuardrailPolicyTemplateOverride).where(
        GuardrailPolicyTemplateOverride.template_id == template_id
    ))
    db.delete(template)
    AuditService(db).record(
        action="guardrail.template.delete",
        actor=principal_actor(principal),
        resource=f"guardrail:template:{template_id}",
        decision="allow",
        reason="删除内容审核策略模板",
    )
    db.commit()


@router.get(
    "/guardrails/policy-templates/{template_id}/versions",
    response_model=list[GuardrailPolicyTemplateVersionRead],
)
def list_guardrail_policy_template_versions(
    template_id: str,
    _principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    get_or_404(db, GuardrailPolicyTemplate, template_id, "GuardrailPolicyTemplate")
    return db.scalars(
        select(GuardrailPolicyTemplateVersion)
        .where(GuardrailPolicyTemplateVersion.template_id == template_id)
        .order_by(GuardrailPolicyTemplateVersion.version.desc())
    ).all()


@router.post(
    "/guardrails/policy-templates/{template_id}/versions/{version}/restore",
    response_model=GuardrailPolicyTemplateRead,
)
def restore_guardrail_policy_template_version(
    template_id: str,
    version: int,
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    template = get_or_404(db, GuardrailPolicyTemplate, template_id, "GuardrailPolicyTemplate")
    row = db.scalar(
        select(GuardrailPolicyTemplateVersion).where(
            GuardrailPolicyTemplateVersion.template_id == template_id,
            GuardrailPolicyTemplateVersion.version == version,
        )
    )
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "模板版本不存在", status_code=404)
    policy_templates.restore_template_version(db, template, row, actor=principal_actor(principal))
    AuditService(db).record(
        action="guardrail.template.restore",
        actor=principal_actor(principal),
        resource=f"guardrail:template:{template_id}",
        decision="allow",
        reason="恢复内容审核策略模板版本",
        detail={"restored_version": version, "version": template.version},
    )
    db.commit()
    db.refresh(template)
    return policy_templates.template_payload(template)


@router.put(
    "/guardrails/policy-templates/{template_id}/override",
    response_model=GuardrailPolicyTemplateOverrideRead,
)
def upsert_guardrail_policy_template_override(
    template_id: str,
    payload: GuardrailPolicyTemplateOverrideUpdate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    policy_templates.ensure_builtin_templates(db)
    if db.get(GuardrailPolicyTemplate, template_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, "策略模板不存在", status_code=404)
    policies = None
    if payload.policies is not None:
        try:
            policies = policy_templates.normalize_template_policies(payload.policies)
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    override = policy_templates.upsert_override(
        db,
        template_id=template_id,
        tenant_id=principal.tenant_id,
        enabled=payload.enabled,
        policies=policies,
        actor=principal_actor(principal),
    )
    AuditService(db).record(
        action="guardrail.template.override",
        actor=principal_actor(principal),
        resource=f"guardrail:template:{template_id}",
        decision="allow",
        reason="设置内容审核策略模板覆盖",
        detail={"enabled": override.enabled, "customized": override.policies is not None},
    )
    db.commit()
    return GuardrailPolicyTemplateOverrideRead(
        template_id=template_id,
        enabled=override.enabled,
        policies=override.policies,
        overridden=True,
    )


@router.delete("/guardrails/policy-templates/{template_id}/override")
def delete_guardrail_policy_template_override(
    template_id: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    removed = policy_templates.delete_override(
        db, tenant_id=principal.tenant_id, template_id=template_id
    )
    AuditService(db).record(
        action="guardrail.template.override.delete",
        actor=principal_actor(principal),
        resource=f"guardrail:template:{template_id}",
        decision="allow",
        reason="清除内容审核策略模板覆盖",
    )
    db.commit()
    return {"overridden": False, "removed": removed}


@router.post("/guardrails/policy-templates/{template_id}/apply")
def apply_guardrail_policy_template(
    template_id: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    policy_templates.ensure_builtin_templates(db)
    template = db.get(GuardrailPolicyTemplate, template_id)
    if template is None:
        raise AppError(ErrorCode.NOT_FOUND, "策略模板不存在", status_code=404)
    override = policy_templates.get_override(
        db, tenant_id=principal.tenant_id, template_id=template_id
    )
    if not policy_templates.is_effective_enabled(template, override):
        raise AppError(ErrorCode.VALIDATION_ERROR, "策略模板已停用", status_code=422)
    try:
        docs = policy_templates.normalize_template_policies(
            policy_templates.effective_policies(template, override)
        )
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    existing = set(db.scalars(select(GuardrailPolicy.name)).all())
    created = 0
    skipped: list[str] = []
    for doc in docs:
        if doc["name"] in existing:
            skipped.append(doc["name"])
            continue
        db.add(GuardrailPolicy(tenant_id=principal.tenant_id, **doc))
        created += 1
    db.flush()
    AuditService(db).record(
        action="guardrail.policy.template.apply",
        actor=principal_actor(principal),
        resource=f"guardrail:template:{template_id}",
        decision="allow",
        reason="应用内容审核策略模板",
        detail={"created": created, "skipped": skipped, "version": template.version},
    )
    db.commit()
    return {
        "created": created,
        "skipped": skipped,
        "template": template_id,
        "version": template.version,
    }
