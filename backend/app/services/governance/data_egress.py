"""Tenant-scoped gate for requests carrying agent data.

## 从「目的地白名单」到「目的地 × 级别矩阵」

最初这里只有一个问题：**这个目的地获批了吗**。于是白名单是
`{"租户": ["model:https://api.example.com/v1/chat/completions"]}`，
放行之后不论负载里装的是公开资料还是并购方案，都走同一条通道。
`security.md` 把这一点写成了已知限制。

数据分级（V0.5）补上了第二个维度：**这个目的地允许接收多敏感的数据**。
配置向后兼容——字符串条目等价于「不限级别」（老部署升级后行为不变），
对象条目才带 `max_sensitivity`：

```json
{
  "<tenant-id>": [
    "model:https://legacy.example.com/v1/chat/completions",
    {"target": "model:https://api.example.com/v1/chat/completions", "max_sensitivity": "L2"},
    {"target": "mcp:office:https://mcp.example.com/rpc", "max_sensitivity": "L3"}
  ]
}
```

## 为什么拒绝要发生在「发出之前」

事后审计只能止损，不能防损：请求一旦离开本进程，数据就已经到了对方手里。
所以检查放在序列化之后、`httpx` 发请求之前，并且**不把 payload 写进日志或错误信息**
——错误信息本身也会被客户端、日志、工单系统二次传播。

## 级别从哪来

调用点拿不到「这次运行用了哪些数据」，也不该为此把 sensitivity 透传进每一层。
`AgentRuntime` 在构建上下文后把会话级别写进 `sensitivity` 模块的上下文变量，
这里读取它；显式传入时以传入值为准（工具侧按工具声明的上限再收紧）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_var, run_id_var
from app.core.tenancy import current_tenant
from app.services.governance import sensitivity

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DestinationRule:
    """一条目的地规则：目标 + 允许接收的最严级别。"""

    target: str
    max_sensitivity: str


def _parse_entry(entry: Any) -> DestinationRule | None:
    """解析白名单条目。字符串是旧格式，等价于「不限级别」。"""
    if isinstance(entry, str):
        text = entry.strip()
        return DestinationRule(text, sensitivity.HIGHEST) if text else None
    if isinstance(entry, dict):
        target = str(entry.get("target") or "").strip()
        if not target:
            return None
        return DestinationRule(
            target,
            sensitivity.normalize_or(entry.get("max_sensitivity"), sensitivity.HIGHEST),
        )
    return None


def rules_for(tenant_id: str) -> tuple[DestinationRule, ...]:
    """某个租户的规则。

    **不做跨租户回落**：按租户 id 精确取值，没有配置就是空列表（等于全部拒绝）。
    「没配置就继承 default」听起来方便，实际是把 A 租户批准的目的地
    默认发给 B 租户——租户级控制最不该有的就是隐式共享。
    """
    raw = settings.data_egress_allowlist or {}
    entries = raw.get(tenant_id) or ()
    parsed = (_parse_entry(item) for item in entries)
    return tuple(rule for rule in parsed if rule is not None)


def _audit(*, action: str, entry: str, level: str, reason: str | None, decision: str) -> None:
    """写一条外发审计。

    **用独立会话**：外发检查发生在一次运行中途，调用方的事务里可能还有未提交的
    会话状态。在主会话里 commit 会把半截运行状态一起落库，不 commit 则拒绝记录
    会随回滚消失——两个都不对，所以这里宁可多开一次连接。

    审计失败绝不遮蔽真正的拒绝：拒绝必须照常抛出。
    """
    try:
        from app.db.session import SessionLocal
        from app.services.audit.service import AuditService

        with SessionLocal() as session:
            AuditService(session).record(
                action=action,
                actor=sensitivity.actor_of(),
                resource=f"egress:{entry}",
                decision=decision,
                reason=reason,
                detail={
                    "destination_hash": sha256(entry.encode()).hexdigest(),
                    "sensitivity": level,
                },
            )
            session.commit()
    except Exception:
        logger.exception("failed to write egress audit")


def check_destination(kind: str, destination: str, level: str | None = None) -> None:
    """检查一次外发是否被允许；不允许就抛 403，且不泄露负载内容。

    `level` 为空时取当前运行级别（由 AgentRuntime 设置）。
    """
    if not settings.data_egress_enabled:
        return

    tenant_id = current_tenant()
    entry = f"{kind}:{destination}"
    rule = next((item for item in rules_for(tenant_id) if item.target == entry), None)
    effective_level = sensitivity.effective(level if level is not None else sensitivity.run_level())
    allowed = rule is not None and not sensitivity.exceeds(effective_level, rule.max_sensitivity)
    principal = principal_var.get()

    logger.info(
        "data egress policy decision",
        extra={
            "fields": {
                "tenant_id": tenant_id,
                "run_id": run_id_var.get(),
                "actor": (principal.user_id or principal.key_id) if principal else None,
                "kind": kind,
                "destination_hash": sha256(entry.encode()).hexdigest(),
                "decision": "allow" if allowed else "deny",
                "sensitivity": effective_level,
                "max_sensitivity": rule.max_sensitivity if rule else None,
            }
        },
    )

    if not allowed:
        reason = (
            f"数据级别 {sensitivity.describe(effective_level)} 超过目的地上限 "
            f"{sensitivity.describe(rule.max_sensitivity)}"
            if rule is not None
            else "数据外发目的地未获授权"
        )
        _audit(
            action="egress.deny",
            entry=entry,
            level=effective_level,
            reason=reason,
            decision="deny",
        )
        raise AppError(
            ErrorCode.POLICY_DENIED,
            reason,
            status_code=403,
            details={
                "destination_kind": kind,
                "sensitivity": effective_level,
                "max_sensitivity": rule.max_sensitivity if rule else None,
            },
        )

    # 放行也留痕，但只对机密及以上：公开/内部数据的外发量太大，
    # 全记会让审计表变成第二份请求日志。
    if sensitivity.rank(effective_level) >= sensitivity.rank("L3"):
        _audit(
            action="egress.allow",
            entry=entry,
            level=effective_level,
            reason=None,
            decision="allow",
        )
