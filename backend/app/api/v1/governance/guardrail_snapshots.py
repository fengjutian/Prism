"""治理端点：Prompt 防火墙的策略快照与策略模板。

从 `governance.py` 拆出来的——快照/模板的读写，和策略 CRUD 分开放。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.v1.governance.governance import _apply_documents, _normalize_documents, _snapshot_current
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import GuardrailPolicy, GuardrailPolicySnapshot
from app.schemas.dto import (
    GuardrailPolicySnapshotCreate,
    GuardrailPolicySnapshotDetail,
    GuardrailPolicySnapshotRead,
)
from app.services.audit.service import AuditService
from app.services.governance import guardrails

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


@router.get("/guardrails/policy-templates")
def list_guardrail_policy_templates(
    _principal: Principal = Depends(require_permission(READ)),
):
    return {
        "templates": [
            {
                "id": template["id"],
                "name": template["name"],
                "description": template["description"],
                "policy_count": len(template["policies"]),
                "policies": template["policies"],
            }
            for template in guardrails.POLICY_TEMPLATES
        ]
    }


@router.post("/guardrails/policy-templates/{template_id}/apply")
def apply_guardrail_policy_template(
    template_id: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    template = next((item for item in guardrails.POLICY_TEMPLATES if item["id"] == template_id), None)
    if template is None:
        raise AppError(ErrorCode.NOT_FOUND, "策略模板不存在", status_code=404)
    docs = _normalize_documents(template["policies"])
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
        detail={"created": created, "skipped": skipped},
    )
    db.commit()
    return {"created": created, "skipped": skipped, "template": template_id}
