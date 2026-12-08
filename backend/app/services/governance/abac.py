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

## 按组共享与规则的关系

`resource_grants`（见 `services/identity/user_groups.py`）是**加法**：
它只能让一条本来被拒绝的判定变成放行，顺序是
「敏感级别上限 → 显式 deny 规则 → 显式 allow 规则 → 组共享 → 默认拒绝」。
把 deny 排在共享前面是有意的：管理员写下「禁止所有人」时，
一次共享不该把它抵消掉。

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
from app.core import request_cache
from app.core.security import Principal
from app.models.entities import AbacRule, Conversation, Membership
from app.services.audit.service import AuditService
from app.services.governance import sensitivity
from app.services.identity import user_groups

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
    # 成员可读的数据级别上限（V0.5）：规则可以写成
    # {"sensitivity": "$subject.max_sensitivity"}，语义是「不超过我能看的级别」。
    "$subject.max_sensitivity": "max_sensitivity",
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
    """把资源对象拍平成可匹配的属性字典。

    `sensitivity` / `sensitivity_cap` 是 V0.5 加的第一类属性：
    它们**不进 `labels`**——级别要能比较、要能被外发与留存复用，
    塞进自由标签会退化成"可选备注"（见 docs/features/governance/information-confidentiality.md §4.2）。
    """
    attrs: dict[str, Any] = {}
    for name in ("id", "name", "owner_id", "tenant_id", "sensitivity", "sensitivity_cap"):
        value = getattr(resource, name, None)
        if value is not None:
            attrs[name] = value
    attrs.update(_flatten_labels(getattr(resource, "labels", None)))
    return attrs


def member_sensitivity_limit(db: Session, principal: Principal) -> str:
    """成员的可读级别上限；没有会员记录或分级关闭时是 L4（不限制）。

    对象存储的是 `principal.key_id`（与 OIDC 的 subject 对齐，见 identity/tenants.py），
    不是 user_id：`Membership.subject` 的唯一键就是它。
    """
    if not sensitivity.enabled():
        return sensitivity.HIGHEST
    if principal.platform_admin:
        return sensitivity.HIGHEST
    if principal.role == "admin" and settings.abac_admin_bypass:
        return sensitivity.HIGHEST
    subject = principal.key_id or principal.user_id
    if not subject:
        return sensitivity.default_level()
    # 一次请求里这段会被调用多次（鉴权一次 + 每次 enforce 一次），
    # 而结果只取决于 subject，没有理由重复查库。
    return request_cache.cached(
        db, ("abac.member_sensitivity", subject), lambda: _read_member_sensitivity(db, subject)
    )


def _read_member_sensitivity(db: Session, subject: str) -> str:
    row = db.scalar(select(Membership).where(Membership.subject == subject))
    if row is None:
        return sensitivity.HIGHEST
    return sensitivity.normalize_or(getattr(row, "max_sensitivity", None), sensitivity.HIGHEST)


def _subject_attributes(db: Session, principal: Principal) -> dict[str, Any]:
    return {
        "user_id": principal.user_id or principal.key_id,
        "key_id": principal.key_id,
        "role": principal.role,
        "max_sensitivity": member_sensitivity_limit(db, principal),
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


def _matches_resource(rule: AbacRule, subject: dict[str, Any], attrs: dict[str, Any]) -> bool:
    for key, expected in (rule.match or {}).items():
        if isinstance(expected, str) and expected in _SUBJECT_REFS:
            expected = subject[_SUBJECT_REFS[expected]]
        actual = attrs.get(key)
        # 统一按字符串比较：JSON 里的数字/布尔与库里的值类型可能不一致，
        # 让「1」和 1 等价比让规则静默不匹配更不容易出错。
        if actual is None or str(actual) != str(expected):
            return False
    return True


def load_rules(db: Session, *, resource_type: str, action: str) -> Sequence[AbacRule]:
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
    granted: frozenset[str] | None = None,
    subject: dict[str, Any] | None = None,
) -> AbacDecision:
    """对单个资源做授权判定。

    判定顺序：**分级上限 → ABAC 开关 → 平台超管 → admin 绕过 →
    deny 规则 → allow 规则 → 组共享 → 默认拒绝**。
    分级上限排在最前面，是因为它回答的是「这个人能不能看这个级别的数据」，
    而不是「要不要走资源规则」——把机密文档给一个上限 L2 的成员，
    就算他命中了 owner 放行规则也不该放行。

    组共享（`resource_grants`）排在规则之后：它只能把「默认拒绝」变成放行，
    不能盖过一条显式 deny。

    `subject` 与 `granted` 可以由调用方预先算好传进来：它们只取决于**身份**
    （以及 resource_type / action），与具体资源无关。批量判定（例如
    `conversation_read_filter` 要遍历整个租户的会话）必须传，否则每一行都会
    重查一次成员分级与组共享——那是 N+1，不是「授权逻辑的一部分」。
    """
    if sensitivity.enabled():
        # 分级上限是**逐资源**的判定，不能因为 subject 被预先算好就跳过。
        if subject is None:
            subject = _subject_attributes(db, principal)
        level = getattr(resource, "sensitivity", None)
        if level is not None and sensitivity.exceeds(level, subject["max_sensitivity"]):
            return AbacDecision(
                False,
                f"数据级别 {sensitivity.describe(level)} 超过可读上限 "
                f"{sensitivity.describe(subject['max_sensitivity'])}",
                None,
                None,
                True,
            )

    if not settings.abac_enabled:
        return AbacDecision(True, "ABAC 已关闭，沿用角色授权")
    if resource_type not in RESOURCE_TYPES:
        return AbacDecision(True, f"{resource_type} 未纳入资源级授权，沿用角色授权")
    if principal.platform_admin:
        return AbacDecision(True, "平台超管不受资源级授权约束")
    if principal.role == "admin" and settings.abac_admin_bypass:
        return AbacDecision(True, "admin 默认绕过资源级授权（ABAC_ADMIN_BYPASS）")

    candidates = rules if rules is not None else load_rules(db, resource_type=resource_type, action=action)
    if not candidates:
        return AbacDecision(True, "该资源类型未配置 ABAC 规则，沿用角色授权")

    subject = subject or _subject_attributes(db, principal)
    attrs = resource_attributes(resource)
    denies: list[AbacRule] = []
    allows: list[AbacRule] = []
    for rule in candidates:
        if not _matches_subject(rule, principal):
            continue
        if not _matches_resource(rule, subject, attrs):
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
    # 组共享排在 deny / allow 规则之后：它是「额外放行」，不是「无视规则」。
    if granted is None:
        granted = granted_resource_ids(db, principal, resource_type=resource_type, action=action)
    resource_id = str(getattr(resource, "id", "") or "")
    if resource_id and resource_id in granted:
        return AbacDecision(True, "资源已通过用户组共享给该身份", None, None, True)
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

    _record_deny_and_raise(
        db,
        principal,
        decision,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id or str(getattr(resource, "id", "") or ""),
    )


def _record_deny_and_raise(
    db: Session,
    principal: Principal,
    decision: AbacDecision,
    *,
    action: str,
    resource_type: str,
    resource_id: str,
) -> None:
    """写拒绝审计后抛 403。审计必须在这里自行提交。"""
    AuditService(db).record(
        action="abac.deny",
        actor="anonymous" if principal.is_anonymous else f"key:{principal.key_id}",
        resource=f"{resource_type}:{resource_id}",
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
            "resource_id": resource_id,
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

    分级上限**先于**规则生效：列表里混着 L1 和 L4 时，上限 L2 的成员连
    「这条记录存在」都不该看到，所以先按级别筛一遍，再看规则。
    没有规则（或 admin 绕过）时原样返回，避免无谓的逐行判定。
    """
    materialized = list(items)
    if sensitivity.enabled():
        cap = member_sensitivity_limit(db, principal)
        materialized = [
            item
            for item in materialized
            if getattr(item, "sensitivity", None) is None or not sensitivity.exceeds(item.sensitivity, cap)
        ]
    if not settings.abac_enabled or principal.platform_admin:
        return materialized
    if principal.role == "admin" and settings.abac_admin_bypass:
        return materialized
    rules = load_rules(db, resource_type=resource_type, action=action)
    if not rules:
        return materialized
    granted = granted_resource_ids(db, principal, resource_type=resource_type, action=action)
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
            granted=granted,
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


def granted_resource_ids(db: Session, principal: Principal, *, resource_type: str, action: str) -> frozenset[str]:
    """当前身份因「按组共享」而可访问的资源 id。

    抽成函数是为了让列表接口只查一次库：`visible()` 逐行调 `decide()`，
    每行都查一次组关系会让列表变成 N+1。
    """
    return user_groups.granted_resource_ids(
        db,
        principal.user_id or principal.key_id,
        resource_type=resource_type,
        action=action,
    )


def can_use_agent(db: Session, principal: Principal, agent: Any) -> bool:
    """「能用这个 Agent 开新会话」：写权限，或组共享里的 `use` 授权。

    为什么不能直接用 `write`：共享的语义是「可以在它上面开会话」，
    不是「可以改它的提示词」。改配置仍然只看 `decide(write)`。
    """
    if decide(db, principal, action="write", resource_type="agent", resource=agent).allowed:
        return True
    grants = granted_resource_ids(db, principal, resource_type="agent", action="use")
    return str(getattr(agent, "id", "") or "") in grants


def enforce_agent_use(db: Session, principal: Principal, *, agent: Any) -> None:
    """会话创建 / 发消息 / 团队运行前的准入：写权限或 `use` 共享。"""
    decision = decide(db, principal, action="write", resource_type="agent", resource=agent)
    if decision.allowed:
        return
    grants = granted_resource_ids(db, principal, resource_type="agent", action="use")
    if str(getattr(agent, "id", "") or "") in grants:
        return
    _record_deny_and_raise(
        db,
        principal,
        AbacDecision(False, decision.reason, decision.rule_id, decision.rule_name, decision.enforced),
        action="use",
        resource_type="agent",
        resource_id=str(getattr(agent, "id", "") or ""),
    )


def owner_of(principal: Principal) -> str:
    """创建资源时的归属人：优先登录人，其次凭据。"""
    return principal.user_id or principal.key_id


def conversation_read_filter(db: Session, principal: Principal | None, column):
    """Return SQL predicates so derived lists can filter before pagination."""
    if not settings.abac_enabled or (
        principal is not None
        and (principal.platform_admin or (principal.role == "admin" and settings.abac_admin_bypass))
    ):
        return ()
    rules = load_rules(db, resource_type="conversation", action="read")
    if not rules:
        return ()
    if principal is None:
        return (column.in_([]),)
    # 身份侧的事实与具体会话无关，算一次逐行复用：分级上限（1 次 Membership 查询）
    # 与组共享集合（1 次 ResourceGrant JOIN）。不预取的话 N 个会话就是 2N 次
    # 额外查询，而这条路径同时被会话列表、运行列表和产物过滤使用。
    subject = _subject_attributes(db, principal) if sensitivity.enabled() else None
    granted = granted_resource_ids(db, principal, resource_type="conversation", action="read")
    ids = [
        row.id
        for row in db.scalars(select(Conversation))
        if decide(
            db,
            principal,
            resource_type="conversation",
            action="read",
            resource=row,
            rules=rules,
            granted=granted,
            subject=subject,
        ).allowed
    ]
    return (column.in_(ids),)
