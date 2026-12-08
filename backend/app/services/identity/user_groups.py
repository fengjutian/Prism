"""用户组与按组资源共享（V1.2 P1）。

设计边界见 `docs/features/governance/user-groups.md`。这里只做两件事：

1. **组成员关系**：`user_group_members.user_id` 指向 `users.id`（人），
   与偏好、ABAC 的主体口径一致——同一个人换一把密钥仍然是同一个组员。
2. **资源授权**：`resource_grants` 把「某个资源」共享给「某个组」。

授权是**加法**：`granted_resource_ids()` 只回答「这个人因为组共享而多拿到了
哪些资源」，判定顺序仍由 `services/governance/abac.py` 决定（敏感级别上限
最先、显式 deny 规则其次）。这样移出组时不需要回收任何东西——下一次判定
查不到组关系，授权自然失效。
"""

from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core import request_cache
from app.core.security import Principal
from app.models.entities import Agent, ResourceGrant, User, UserGroup, UserGroupMember

PERMISSION_READ = "read"
PERMISSION_USE = "use"
PERMISSIONS: tuple[str, ...] = (PERMISSION_READ, PERMISSION_USE)

#: `use` 蕴含 `read`：能开新会话的人当然能看这个 Agent 的配置。
_IMPLIED: dict[str, tuple[str, ...]] = {
    PERMISSION_READ: (PERMISSION_READ, PERMISSION_USE),
    PERMISSION_USE: (PERMISSION_USE,),
}

MAX_MEMBERS = 500
MAX_GRANTS = 100


def _normalize_permission(raw: str) -> str:
    value = (raw or "").strip().lower()
    if value not in PERMISSIONS:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"未知的共享权限 {raw!r}", status_code=422)
    return value


def subject_of(principal: Principal) -> str:
    """当前请求代表的人。API Key / 密码 / OIDC 都会解析到 `users.id`。"""
    return principal.user_id or principal.key_id


# ---------------------------------------------------------------------------
# 组
# ---------------------------------------------------------------------------


def list_groups(db: Session) -> list[UserGroup]:
    return list(db.scalars(select(UserGroup).order_by(UserGroup.created_at, UserGroup.id)).all())


def get_group(db: Session, group_id: str) -> UserGroup:
    group = db.get(UserGroup, group_id)
    if group is None:
        raise AppError(ErrorCode.NOT_FOUND, "用户组不存在", status_code=404)
    return group


def _assert_unique_name(db: Session, name: str, *, exclude_id: str | None = None) -> None:
    statement = select(UserGroup.id).where(UserGroup.name == name)
    if exclude_id:
        statement = statement.where(UserGroup.id != exclude_id)
    if db.scalar(statement.limit(1)) is not None:
        raise AppError(ErrorCode.CONFLICT, f"用户组「{name}」已存在", status_code=409)


def create_group(db: Session, *, name: str, description: str, actor: str) -> UserGroup:
    clean = name.strip()
    if not clean:
        raise AppError(ErrorCode.VALIDATION_ERROR, "用户组名称不能为空", status_code=422)
    _assert_unique_name(db, clean)
    group = UserGroup(name=clean, description=(description or "").strip(), created_by=actor)
    db.add(group)
    db.flush()
    return group


def update_group(
    db: Session,
    group: UserGroup,
    *,
    name: str | None = None,
    description: str | None = None,
) -> UserGroup:
    if name is not None:
        clean = name.strip()
        if not clean:
            raise AppError(ErrorCode.VALIDATION_ERROR, "用户组名称不能为空", status_code=422)
        _assert_unique_name(db, clean, exclude_id=group.id)
        group.name = clean
    if description is not None:
        group.description = description.strip()
    db.flush()
    return group


def delete_group(db: Session, group: UserGroup) -> None:
    """删组同时删成员与授权记录——留下悬空的组 id 只会让判定静默失效。"""
    db.execute(delete(UserGroupMember).where(UserGroupMember.group_id == group.id))
    db.execute(delete(ResourceGrant).where(ResourceGrant.group_id == group.id))
    db.delete(group)
    db.flush()


# ---------------------------------------------------------------------------
# 组成员
# ---------------------------------------------------------------------------


def member_ids(db: Session, group_id: str) -> list[str]:
    return list(
        db.scalars(
            select(UserGroupMember.user_id)
            .where(UserGroupMember.group_id == group_id)
            .order_by(UserGroupMember.created_at, UserGroupMember.id)
        ).all()
    )


def member_counts(db: Session) -> dict[str, int]:
    rows = db.execute(
        select(UserGroupMember.group_id, func.count(UserGroupMember.id)).group_by(UserGroupMember.group_id)
    )
    return dict(rows.all())


def group_ids_for_user(db: Session, user_id: str) -> set[str]:
    if not user_id:
        return set()
    return set(db.scalars(select(UserGroupMember.group_id).where(UserGroupMember.user_id == user_id)).all())


def set_members(db: Session, group: UserGroup, user_ids: list[str]) -> list[str]:
    """全量替换组成员，返回变更后的成员列表。

    只接受**本租户内真实存在**的人：写进一个不存在的 user_id 不会报错，
    只会让这条授权永远不生效——那种「配了却不生效」最难排查。
    """
    unique: list[str] = []
    seen: set[str] = set()
    for raw in user_ids:
        value = (raw or "").strip()
        if value and value not in seen:
            seen.add(value)
            unique.append(value)
    if len(unique) > MAX_MEMBERS:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"一个用户组最多 {MAX_MEMBERS} 人", status_code=422)

    if unique:
        known = set(db.scalars(select(User.id).where(User.id.in_(unique))).all())
        missing = [item for item in unique if item not in known]
        if missing:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"用户不存在：{', '.join(missing[:5])}",
                status_code=422,
            )

    db.execute(delete(UserGroupMember).where(UserGroupMember.group_id == group.id))
    for user_id in unique:
        db.add(UserGroupMember(group_id=group.id, user_id=user_id))
    db.flush()
    return unique


def groups_for_user(db: Session, user_id: str) -> list[UserGroup]:
    ids = group_ids_for_user(db, user_id)
    if not ids:
        return []
    return list(db.scalars(select(UserGroup).where(UserGroup.id.in_(ids)).order_by(UserGroup.name)).all())


# ---------------------------------------------------------------------------
# 资源授权
# ---------------------------------------------------------------------------


def grants_for(db: Session, *, resource_type: str, resource_id: str) -> list[ResourceGrant]:
    return list(
        db.scalars(
            select(ResourceGrant)
            .where(
                ResourceGrant.resource_type == resource_type,
                ResourceGrant.resource_id == resource_id,
            )
            .order_by(ResourceGrant.created_at, ResourceGrant.id)
        ).all()
    )


def replace_grants(
    db: Session,
    *,
    resource_type: str,
    resource_id: str,
    grants: list[tuple[str, str]],
    actor: str,
) -> list[ResourceGrant]:
    """全量替换某个资源的共享清单。

    重复的 `group_id` 只留第一条：一份授权出现两条只会在回收时漏掉一条。
    """
    if len(grants) > MAX_GRANTS:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"一个资源最多共享给 {MAX_GRANTS} 个组", status_code=422)

    seen: set[str] = set()
    normalized: list[tuple[str, str]] = []
    for group_id, permission in grants:
        value = (group_id or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        normalized.append((value, _normalize_permission(permission)))

    if seen:
        known = set(db.scalars(select(UserGroup.id).where(UserGroup.id.in_(seen))).all())
        missing = sorted(seen - known)
        if missing:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"用户组不存在：{', '.join(missing[:5])}",
                status_code=422,
            )

    db.execute(
        delete(ResourceGrant).where(
            ResourceGrant.resource_type == resource_type,
            ResourceGrant.resource_id == resource_id,
        )
    )
    for group_id, permission in normalized:
        db.add(
            ResourceGrant(
                resource_type=resource_type,
                resource_id=resource_id,
                group_id=group_id,
                permission=permission,
                created_by=actor,
            )
        )
    db.flush()
    return grants_for(db, resource_type=resource_type, resource_id=resource_id)


def revoke_resource(db: Session, *, resource_type: str, resource_id: str) -> None:
    """资源被删时清掉共享记录（组还在，只是不再指向任何东西）。"""
    db.execute(
        delete(ResourceGrant).where(
            ResourceGrant.resource_type == resource_type,
            ResourceGrant.resource_id == resource_id,
        )
    )


def granted_resource_ids(
    db: Session,
    user_id: str,
    *,
    resource_type: str,
    action: str,
) -> frozenset[str]:
    """这个人因组共享而可访问的资源 id 集合。

    `action` 用 ABAC 的动作词（read / write / use）：
    - read → 命中 `read` 与 `use` 两种授权（use 蕴含 read）；
    - use → 只命中 `use`；
    - write → 永远不命中：改配置必须是真的有写权限，不能被共享提权。
    """
    if action not in _IMPLIED or not user_id:
        return frozenset()
    # 同一个人在一次请求里会被问很多次（每个资源判定一次）：结果只取决于
    # (user_id, resource_type, action)，按请求缓存。
    return request_cache.cached(
        db,
        ("identity.grants", user_id, resource_type, action),
        lambda: _granted_resource_ids_uncached(db, user_id, resource_type=resource_type, action=action),
    )


def _granted_resource_ids_uncached(
    db: Session, user_id: str, *, resource_type: str, action: str
) -> frozenset[str]:
    rows = db.execute(
        select(ResourceGrant.resource_id)
        .join(UserGroupMember, UserGroupMember.group_id == ResourceGrant.group_id)
        .where(
            UserGroupMember.user_id == user_id,
            ResourceGrant.resource_type == resource_type,
            ResourceGrant.permission.in_(_IMPLIED[action]),
        )
    ).all()
    return frozenset(row[0] for row in rows)


def permission_for(
    db: Session,
    user_id: str,
    *,
    resource_type: str,
    resource_id: str,
) -> str | None:
    """这个人对某个资源拿到的最高共享权限；没有共享时返回 None。"""
    if not user_id:
        return None
    values = set(
        db.scalars(
            select(ResourceGrant.permission)
            .join(UserGroupMember, UserGroupMember.group_id == ResourceGrant.group_id)
            .where(
                UserGroupMember.user_id == user_id,
                ResourceGrant.resource_type == resource_type,
                ResourceGrant.resource_id == resource_id,
            )
        ).all()
    )
    if PERMISSION_USE in values:
        return PERMISSION_USE
    if PERMISSION_READ in values:
        return PERMISSION_READ
    return None


def shared_agent_ids_for_user(db: Session, user_id: str) -> set[str]:
    """「共享给我的 Agent」：列表页用来区分自有与共享。"""
    return set(
        db.scalars(
            select(ResourceGrant.resource_id)
            .join(UserGroupMember, UserGroupMember.group_id == ResourceGrant.group_id)
            .where(
                UserGroupMember.user_id == user_id,
                ResourceGrant.resource_type == "agent",
            )
        ).all()
    )


def assert_agent_exists(db: Session, agent_id: str) -> Agent:
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise AppError(ErrorCode.NOT_FOUND, "Agent not found", status_code=404)
    return agent
