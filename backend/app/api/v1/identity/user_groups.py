"""用户组与按组资源共享接口（V1.2 P1）。

设计见 `docs/features/governance/user-groups.md`。三条边界：

- **组只影响资源共享**，不改变任何 RBAC 权限点——`viewer` 不会因为入组
  而拿到 `write:agents`；
- **管理组和成员需要 `write:members`**（管理员），共享某个 Agent 需要
  对该 Agent 的写权限：能改它的人才有资格决定它共享给谁；
- 删除组会连同成员与共享记录一起清理，不做「软删」——软删的组仍会被
  `granted_resource_ids()` 查出来，等于授权没回收。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.security import READ, WRITE_AGENTS, WRITE_MEMBERS, Principal
from app.db.session import get_db
from app.models.entities import Agent, User, UserGroup
from app.schemas.dto import ErrorEnvelope
from app.schemas.user_groups_dto import (
    AgentAccessRead,
    GroupMembersReplace,
    ResourceGrantRead,
    ResourceGrantsReplace,
    UserGroupCreate,
    UserGroupDetail,
    UserGroupMemberRead,
    UserGroupRead,
    UserGroupUpdate,
)
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.identity import user_groups as groups

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "名称冲突"},
    422: {"model": ErrorEnvelope, "description": "参数不合法"},
}

router = APIRouter(prefix="/api/v1", tags=["user-groups"], dependencies=[Depends(get_principal)])


def _group_read(group: UserGroup, member_count: int) -> UserGroupRead:
    return UserGroupRead(
        id=group.id,
        name=group.name,
        description=group.description or "",
        created_by=group.created_by,
        member_count=member_count,
        created_at=group.created_at,
        updated_at=group.updated_at,
    )


def _group_detail(db: Session, group: UserGroup) -> UserGroupDetail:
    ids = groups.member_ids(db, group.id)
    people: dict[str, User] = {}
    if ids:
        people = {user.id: user for user in db.scalars(select(User).where(User.id.in_(ids))).all()}
    members = [
        UserGroupMemberRead(
            user_id=user_id,
            display_name=(people[user_id].display_name if user_id in people else ""),
            subject=(people[user_id].subject if user_id in people else ""),
        )
        # 组员可能被删除：保留 id，让界面能显示「已失效」而不是静默少一行。
        for user_id in ids
    ]
    return UserGroupDetail(
        **_group_read(group, len(ids)).model_dump(),
        members=members,
    )


def _grant_read(grant, names: dict[str, str]) -> ResourceGrantRead:
    return ResourceGrantRead(
        id=grant.id,
        group_id=grant.group_id,
        group_name=names.get(grant.group_id, "（已删除）"),
        permission=grant.permission,
        created_at=grant.created_at,
    )


# ---------------------------------------------------------------------------
# 组
# ---------------------------------------------------------------------------


@router.get("/user-groups", response_model=list[UserGroupRead], responses=_ERRORS, summary="用户组列表")
def list_user_groups(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    counts = groups.member_counts(db)
    return [_group_read(group, counts.get(group.id, 0)) for group in groups.list_groups(db)]


@router.post(
    "/user-groups",
    response_model=UserGroupDetail,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
    summary="创建用户组",
)
def create_user_group(
    payload: UserGroupCreate,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    group = groups.create_group(
        db,
        name=payload.name,
        description=payload.description,
        actor=principal_actor(principal),
    )
    AuditService(db).record(
        action="user_group.created",
        actor=principal_actor(principal),
        resource=f"user_group:{group.id}",
        decision="allow",
        reason=group.name,
    )
    db.commit()
    db.refresh(group)
    return _group_detail(db, group)


@router.get("/user-groups/{group_id}", response_model=UserGroupDetail, responses=_ERRORS, summary="用户组详情")
def get_user_group(
    group_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return _group_detail(db, groups.get_group(db, group_id))


@router.patch("/user-groups/{group_id}", response_model=UserGroupDetail, responses=_ERRORS, summary="更新用户组")
def update_user_group(
    group_id: str,
    payload: UserGroupUpdate,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    group = groups.get_group(db, group_id)
    groups.update_group(db, group, name=payload.name, description=payload.description)
    AuditService(db).record(
        action="user_group.updated",
        actor=principal_actor(principal),
        resource=f"user_group:{group_id}",
        decision="allow",
        reason=group.name,
        detail={"fields": sorted(payload.model_fields_set)},
    )
    db.commit()
    db.refresh(group)
    return _group_detail(db, group)


@router.delete(
    "/user-groups/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
    summary="删除用户组",
)
def delete_user_group(
    group_id: str,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    """删除组 = 回收它名下所有共享：组不在了，授权就不该再命中。"""
    group = groups.get_group(db, group_id)
    groups.delete_group(db, group)
    AuditService(db).record(
        action="user_group.deleted",
        actor=principal_actor(principal),
        resource=f"user_group:{group_id}",
        decision="allow",
        reason=group.name,
    )
    db.commit()
    return None


@router.put(
    "/user-groups/{group_id}/members",
    response_model=UserGroupDetail,
    responses=_ERRORS,
    summary="全量替换组成员",
)
def replace_user_group_members(
    group_id: str,
    payload: GroupMembersReplace,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    group = groups.get_group(db, group_id)
    before = set(groups.member_ids(db, group_id))
    after = set(groups.set_members(db, group, payload.user_ids))
    AuditService(db).record(
        action="user_group.members_replaced",
        actor=principal_actor(principal),
        resource=f"user_group:{group_id}",
        decision="allow",
        reason=group.name,
        # 只记增删的 id：成员列表可能很长，审计里留全量没有排查价值。
        detail={
            "added": sorted(after - before),
            "removed": sorted(before - after),
            "total": len(after),
        },
    )
    db.commit()
    db.refresh(group)
    return _group_detail(db, group)


# ---------------------------------------------------------------------------
# Agent 共享
# ---------------------------------------------------------------------------


@router.get(
    "/agents/{agent_id}/access",
    response_model=AgentAccessRead,
    responses=_ERRORS,
    summary="Agent 的共享范围与我的权限来源",
)
def get_agent_access(
    agent_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    grants = groups.grants_for(db, resource_type="agent", resource_id=agent_id)
    names = {group.id: group.name for group in groups.list_groups(db)}
    return AgentAccessRead(
        agent_id=agent.id,
        owner_id=agent.owner_id,
        grants=[_grant_read(grant, names) for grant in grants],
        my_permission=groups.permission_for(
            db, groups.subject_of(principal), resource_type="agent", resource_id=agent_id
        ),
    )


@router.put(
    "/agents/{agent_id}/access",
    response_model=AgentAccessRead,
    responses=_ERRORS,
    summary="全量替换 Agent 的共享清单",
)
def replace_agent_access(
    agent_id: str,
    payload: ResourceGrantsReplace,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """共享给谁，由「能改这个 Agent 的人」决定。

    这里要求 `write:agents`：共享清单是资源的写操作，只看 `read` 会让任意
    viewer 重写别人 Agent 的共享范围（ABAC 在「没有 agent/write 规则」时是
    fail-open 的，不能把它当成唯一防线）。
    """
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    grants = groups.replace_grants(
        db,
        resource_type="agent",
        resource_id=agent_id,
        grants=[(item.group_id, item.permission) for item in payload.grants],
        actor=principal_actor(principal),
    )
    AuditService(db).record(
        action="agent.access_updated",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="更新 Agent 共享范围",
        detail={"groups": [grant.group_id for grant in grants]},
    )
    db.commit()
    names = {group.id: group.name for group in groups.list_groups(db)}
    return AgentAccessRead(
        agent_id=agent.id,
        owner_id=agent.owner_id,
        grants=[_grant_read(grant, names) for grant in grants],
        my_permission=groups.permission_for(
            db, groups.subject_of(principal), resource_type="agent", resource_id=agent_id
        ),
    )
