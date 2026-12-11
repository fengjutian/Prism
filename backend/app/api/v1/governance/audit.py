"""审计查询：事件列表、动作清单、哈希链校验与外部锚定。

审计是**只读 + 追加**的：这里没有更新或删除端点的入口，校验端点也只指出
首个断裂点，不会去修链。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import CONFLICT_ERRORS
from app.api.deps import principal_actor, require_permission
from app.api.helpers import count_rows
from app.api.pagination import MAX_PAGE_SIZE, PageParams
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import AuditAnchor, AuditLog
from app.schemas.dto import AuditAnchorRead, AuditLogRead, AuditVerifyResult, Page, as_read
from app.services.audit.anchor import anchor_once, verify_with_anchors
from app.services.audit.service import prefix_condition

router = APIRouter()


@router.get("/audit-logs/verify", response_model=AuditVerifyResult)
def verify_audit_logs(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """校验当前租户的审计哈希链（含外部锚点），指出首个断裂点。"""
    report = verify_with_anchors(db)
    return AuditVerifyResult(
        valid=report.valid,
        checked=report.chain.checked,
        legacy=report.chain.legacy,
        broken_at=report.chain.broken_at,
        reason=report.chain.reason,
        anchored_seq=report.anchored_seq,
        anchor_count=report.anchor_count,
        anchors_valid=report.anchors_valid,
        anchors_pending=report.pending,
        anchor_broken_at=report.anchor_broken_at,
    )


@router.post(
    "/audit-logs/anchor",
    response_model=AuditAnchorRead,
    status_code=status.HTTP_201_CREATED,
    responses=CONFLICT_ERRORS,
)
def anchor_audit_logs(
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    """立即把当前链头锚定一次（运维手动触发）。

    锚定本身会写一条 `audit.anchor`，链头随之前进；因此连续调用会锚到新的链头。
    同一个链头被并发锚定时由唯一约束兜底，不会产生重复行。
    """
    anchor = anchor_once(db, actor=principal_actor(principal))
    if anchor is None:
        raise AppError(ErrorCode.NOT_FOUND, "当前没有可锚定的审计记录", status_code=404)
    return anchor


@router.get(
    "/audit-logs/anchors",
    response_model=list[AuditAnchorRead],
    responses=CONFLICT_ERRORS,
)
def list_audit_anchors(
    limit: int = Query(20, ge=1, le=MAX_PAGE_SIZE),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """最近的锚定记录（新的在前）。"""
    return db.scalars(
        select(AuditAnchor).order_by(AuditAnchor.created_at.desc(), AuditAnchor.id).limit(limit)
    ).all()


@router.get("/audit-logs/actions", response_model=list[str])
def list_audit_actions(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """本租户已出现过的审计动作清单。

    给界面做下拉用。**由实际数据生成**，而不是硬编码一份常量表——
    硬编码会跟实现漂移（新增动作时忘了改常量，界面上就选不到）。
    """
    rows = db.scalars(select(AuditLog.action).distinct()).all()
    return sorted(rows)


@router.get("/audit-logs", response_model=Page[AuditLogRead])
def list_audit_logs(
    run_id: str | None = Query(default=None),
    action: str | None = Query(default=None, description="动作前缀，例如 tool. 匹配所有 tool.* 动作"),
    resource: str | None = Query(default=None, description="资源前缀，例如 tool:echo"),
    actor: str | None = Query(default=None, description="操作者前缀，例如 key:"),
    page: PageParams = Depends(),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出审计事件。

    `action` / `resource` / `actor` 都是**前缀匹配**（`run_id` 是精确匹配）：
    动作名有几十种，按前缀才能一次看全一族。通配符 `%` / `_` 会被转义，
    搜 `%` 不会变成"匹配所有"。
    """
    conditions = []
    if run_id:
        conditions.append(AuditLog.run_id == run_id)
    if action:
        conditions.append(prefix_condition(AuditLog.action, action))
    if resource:
        conditions.append(prefix_condition(AuditLog.resource, resource))
    if actor:
        conditions.append(prefix_condition(AuditLog.actor, actor))

    total = count_rows(db, AuditLog, *conditions)
    statement = select(AuditLog)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(AuditLog.created_at.desc(), AuditLog.id).limit(page.limit).offset(page.offset)
    ).all()
    return Page[AuditLogRead](
        items=as_read(AuditLogRead, items), total=total, limit=page.limit, offset=page.offset
    )
