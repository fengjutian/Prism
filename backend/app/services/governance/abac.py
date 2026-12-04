"""资源级授权（ABAC）。

## 与 RBAC 的分工

RBAC 回答「这个角色能不能做这类操作」，ABAC 回答「这个角色能不能对**这一个**
资源做这个操作」。两者是叠加关系，不是替代关系：请求先过 RBAC 的权限点，
再过 ABAC 的资源规则。

## 什么时候 ABAC 才生效

**按资源类型显式开启**：某个租户为 `agent` 配了第一条规则，`agent` 这一类才进入
ABAC 管辖；没有任何规则时完全沿用 RBAC。这样升级不会让存量部署突然全部 403，
也让「规则」和「没有规则」的语义可区分：

- 有规则 → 默认拒绝，必须命中 allow 规则才放行（deny 规则优先）；
- 无规则 → 沿用 RBAC，不隐式收紧。

## 规则怎么表达

一条规则由「主体过滤 + 资源属性等值匹配 + 效果」组成：

```json
{
  "effect": "allow",
  "resource_type": "agent",
  "action": "read",
  "subject_roles": ["developer"],
  "match": {"owner_id": "$subject.user_id"}
}
```

`match` 的键支持 `id` / `name` / `owner_id` / `labels.<key>`，值是字面量或
`$subject.user_id` / `$subject.key_id` / `$subject.role`。故意不做表达式语言：
一旦允许任意函数调用，规则本身就变成执行面。

## 为什么 admin 默认绕过

权限系统最危险的失败模式是「管理员把自己锁在外面」。`ABAC_ADMIN_BYPASS=true`
（默认）让 admin 不受资源规则约束，规则主要约束 developer / viewer；
要做「连管理员也按资源隔离」时把它关掉，此时只有平台超管能兜底。
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import Principal
from app.models.entities import AbacRule, Conversation
from app.services.audit.service import AuditService

logger = logging.getLogger(__name__)

EFFECT_ALLOW = "allow"
EFFECT_DENY = "deny"

# 目前纳入资源级授权的资源类型。新增类型时同步这里的白名单与路由接入点。
RESOURCE_TYPES = ("agent", "knowledge_base", "artifact", "conversation")
ACTIONS = ("read", "write")

_SUBJECT_REFS = {
    "$subject.user_id": "user_id",
    "$subject.key_id": "key_id",
    "$subject.role": "role",
}


@dataclass(frozen=True)
class AbacDecision:
    allowed: bool
    reason: str
    rule_id: str | None = None
    rule_name: str | None = None
    # False 表示该资源类型没有启用 ABAC，结论来自 RBAC
    enforced: bool = False


def _flatten_labels(labels: Any) -> dict[str, Any]:
    if not isinstance(labels, dict):
        return {}
    return {f"labels.{key}": value for key, value in labels.items()}


def resource_attributes(resource: Any) -> dict[str, Any]:
    """把资源对象拍平成可匹配的属性字典。"""
    attrs: dict[str, Any] = {}
    for name in ("id", "name", "owner_id", "tenant_id"):
        value = getattr(resource, name, None)
        if value is not None:
            attrs[name] = value
    attrs.update(_flatten_labels(getattr(resource, "labels", None)))
    return attrs


def _subject_attributes(principal: Principal) -> dict[str, Any]:
    return {
        "user_id": principal.user_id or principal.key_id,
        "key_id": principal.key_id,
        "role": principal.role,
    }


def _matches_subject(rule: AbacRule, principal: Principal) -> bool:
    roles = rule.subject_roles or []
    if roles and principal.role not in roles:
        return False
    users = rule.subject_user_ids or []
    if users:
        identities = {principal.user_id, principal.key_id} - {""}
        if not identities.intersection(str(item) for item in users):
            return False
    return True


def _matches_resource(rule: AbacRule, principal: Principal, attrs: dict[str, Any]) -> bool:
    subject = _subject_attributes(principal)
    for key, expected in (rule.match or {}).items():
        if isinstance(expected, str) and expected in _SUBJECT_REFS:
            expected = subject[_SUBJECT_REFS[expected]]
        actual = attrs.get(key)
        # 统一按字符串比较：JSON 里的数字/布尔与库里的值类型可能不一致，
        # 让「1」和 1 等价比让规则静默不匹配更不容易出错。
        if actual is None or str(actual) != str(expected):
            return False
    return True


def load_rules(
    db: Session, *, resource_type: str, action: str
) -> Sequence[AbacRule]:
    """取出该资源类型 + 动作下所有启用规则（含通配）。"""
    return db.scalars(
        select(AbacRule)
        .where(
            AbacRule.enabled.is_(True),
            AbacRule.resource_type.in_((resource_type, "*")),
            AbacRule.action.in_((action, "*")),
        )
        .order_by(AbacRule.priority, AbacRule.created_at)
    ).all()


def decide(
    db: Session,
    principal: Principal,
    *,
    action: str,
    resource_type: str,
    resource: Any,
    rules: Sequence[AbacRule] | None = None,
) -> AbacDecision:
    """对单个资源做授权判定。"""
    if not settings.abac_enabled:
        return AbacDecision(True, "ABAC 已关闭，沿用角色授权")
    if resource_type not in RESOURCE_TYPES:
        return AbacDecision(True, f"{resource_type} 未纳入资源级授权，沿用角色授权")
    if principal.platform_admin:
        return AbacDecision(True, "平台超管不受资源级授权约束")
    if principal.role == "admin" and settings.abac_admin_bypass:
        return AbacDecision(True, "admin 默认绕过资源级授权（ABAC_ADMIN_BYPASS）")

    candidates = rules if rules is not None else load_rules(
        db, resource_type=resource_type, action=action
    )
    if not candidates:
        return AbacDecision(True, "该资源类型未配置 ABAC 规则，沿用角色授权")

    attrs = resource_attributes(resource)
    denies: list[AbacRule] = []
    allows: list[AbacRule] = []
    for rule in candidates:
        if not _matches_subject(rule, principal):
            continue
        if not _matches_resource(rule, principal, attrs):
            continue
        if rule.effect == EFFECT_DENY:
            denies.append(rule)
        elif rule.effect == EFFECT_ALLOW:
            allows.append(rule)

    if denies:
        rule = denies[0]
        return AbacDecision(False, f"命中拒绝规则「{rule.name}」", rule.id, rule.name, True)
    if allows:
        rule = allows[0]
        return AbacDecision(True, f"命中放行规则「{rule.name}」", rule.id, rule.name, True)
    return AbacDecision(
        False,
        "该资源类型已启用 ABAC，但没有匹配的放行规则（默认拒绝）",
        None,
        None,
        True,
    )


def enforce(
    db: Session,
    principal: Principal,
    *,
    action: str,
    resource_type: str,
    resource: Any,
    rules: Sequence[AbacRule] | None = None,
    resource_id: str | None = None,
) -> AbacDecision:
    """判定并在拒绝时抛 403，同时写一条审计。"""
    decision = decide(
        db,
        principal,
        action=action,
        resource_type=resource_type,
        resource=resource,
        rules=rules,
    )
    if decision.allowed:
        return decision

    AuditService(db).record(
        action="abac.deny",
        actor="anonymous" if principal.is_anonymous else f"key:{principal.key_id}",
        resource=f"{resource_type}:{resource_id or getattr(resource, 'id', '')}",
        decision="deny",
        reason=decision.reason,
        detail={
            "abac_action": action,
            "rule": decision.rule_name,
            "role": principal.role,
            "user_id": principal.user_id or None,
        },
    )
    # 必须自己提交：路由随后抛 403，请求结束时会 close 会话，
    # 未提交的审计记录会随回滚一起消失（工具网关的拒绝路径也是自己提交的）。
    db.commit()
    raise AppError(
        ErrorCode.FORBIDDEN,
        decision.reason,
        status_code=403,
        details={
            "resource_type": resource_type,
            "resource_id": resource_id or getattr(resource, "id", ""),
            "action": action,
            "rule": decision.rule_name,
        },
    )


def visible(
    db: Session,
    principal: Principal,
    *,
    action: str,
    resource_type: str,
    items: Iterable[Any],
) -> list[Any]:
    """过滤列表：只保留当前身份可访问的资源。

    没有规则（或 admin 绕过）时原样返回，避免无谓的逐行判定。
    """
    materialized = list(items)
    if not settings.abac_enabled or principal.platform_admin:
        return materialized
    if principal.role == "admin" and settings.abac_admin_bypass:
        return materialized
    rules = load_rules(db, resource_type=resource_type, action=action)
    if not rules:
        return materialized
    return [
        item
        for item in materialized
        if decide(
            db,
            principal,
            action=action,
            resource_type=resource_type,
            resource=item,
            rules=rules,
        ).allowed
    ]


def has_rules(db: Session, *, resource_type: str) -> bool:
    """该资源类型是否已启用 ABAC。列表接口据此决定要不要全量过滤。"""
    return (
        db.scalar(
            select(AbacRule.id)
            .where(
                AbacRule.enabled.is_(True),
                AbacRule.resource_type.in_((resource_type, "*")),
            )
            .limit(1)
        )
        is not None
    )


def owner_of(principal: Principal) -> str:
    """创建资源时的归属人：优先登录人，其次凭据。"""
    return principal.user_id or principal.key_id


def conversation_read_filter(db: Session, principal: Principal | None, column):
    """Return SQL predicates so derived lists can filter before pagination."""
    if (
        not settings.abac_enabled or (principal is not None and (
            principal.platform_admin or (principal.role == "admin" and settings.abac_admin_bypass)
        ))
    ):
        return ()
    rules = load_rules(db, resource_type="conversation", action="read")
    if not rules:
        return ()
    if principal is None:
        return (column.in_([]),)
    ids = [
        row.id for row in db.scalars(select(Conversation))
        if decide(
            db, principal, resource_type="conversation", action="read",
            resource=row, rules=rules,
        ).allowed
    ]
    return (column.in_(ids),)
