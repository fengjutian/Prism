"""动态按命令出口规则的存储、校验与加载。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.session import SessionLocal
from app.models.entities import EgressCommandRule
from app.services.audit.service import AuditService
from app.services.execution.egress_allowlist import (
    effective_tool_allowlist,
    parse_global_allowlist,
    static_command_entries,
)


def split_allowlist(raw: str) -> list[str]:
    return [item.strip().lower() for item in raw.split(",") if item.strip()]


def _normalize_allowlist(values: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for value in values:
        item = value.strip().lower()
        if item and item not in seen:
            normalized.append(item)
            seen.add(item)
    if not normalized:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "动态出口命令规则白名单不能为空",
            status_code=422,
        )
    return normalized


def _ensure_available(tool_name: str) -> None:
    if not settings.executor_egress_dynamic_rules_enabled:
        raise AppError(
            ErrorCode.CONFLICT,
            "动态出口命令规则未启用（需要 EXECUTOR_EGRESS_DYNAMIC_RULES_ENABLED=true）",
            status_code=409,
        )
    if (settings.executor_network_mode or "").strip().lower() != "allowlist":
        raise AppError(
            ErrorCode.CONFLICT,
            "动态出口命令规则仅在 EXECUTOR_NETWORK_MODE=allowlist 时可用",
            status_code=409,
        )
    if not parse_global_allowlist():
        raise AppError(
            ErrorCode.CONFLICT,
            "动态出口命令规则需要先配置 EXECUTOR_EGRESS_ALLOWLIST",
            status_code=409,
        )
    if static_command_entries(tool_name) is not None:
        raise AppError(
            ErrorCode.CONFLICT,
            f"工具 {tool_name} 已配置静态 EXECUTOR_EGRESS_COMMAND_ALLOWLISTS，动态规则不会生效",
            status_code=409,
        )


def _validate_allowlist(tool_name: str, allowlist: list[str]) -> list[str]:
    tool_allowlist = effective_tool_allowlist(tool_name)
    if not tool_allowlist:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"工具 {tool_name} 没有可用的出口白名单",
            status_code=422,
        )
    allowed = set(tool_allowlist)
    if any(item not in allowed for item in allowlist):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"工具 {tool_name} 的动态出口命令规则必须是当前工具白名单的子集",
            status_code=422,
        )
    return allowlist


def _normalize_tool(tool_name: str) -> str:
    name = tool_name.strip()
    if not name or len(name) > 120:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "动态出口命令规则的工具名不能为空且不能超过 120 个字符",
            status_code=422,
        )
    return name


def _normalize_prefix(command_prefix: str) -> str:
    prefix = command_prefix.strip()
    if not prefix or len(prefix) > 512:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "动态出口命令规则前缀不能为空且不能超过 512 个字符",
            status_code=422,
        )
    return prefix


def list_rules(db: Session, *, tool_name: str | None = None) -> list[EgressCommandRule]:
    query = select(EgressCommandRule)
    if tool_name:
        query = query.where(EgressCommandRule.tool_name == tool_name.strip())
    query = query.order_by(EgressCommandRule.tool_name, EgressCommandRule.command_prefix)
    return list(db.scalars(query).all())


def _audit(
    db: Session,
    *,
    action: str,
    actor: str,
    reason: str,
    row: EgressCommandRule,
) -> None:
    AuditService(db).record(
        action=action,
        actor=actor,
        resource=f"egress-command-rule:{row.id}",
        decision="allow",
        reason=reason,
        detail={
            "id": row.id,
            "tool_name": row.tool_name,
            "command_prefix": row.command_prefix,
            "allowlist": row.allowlist,
            "enabled": row.enabled,
        },
    )


def create_rule(
    db: Session,
    *,
    tool_name: str,
    command_prefix: str,
    allowlist: list[str],
    enabled: bool,
    actor: str,
) -> EgressCommandRule:
    name = _normalize_tool(tool_name)
    prefix = _normalize_prefix(command_prefix)
    normalized = _validate_allowlist(name, _normalize_allowlist(allowlist))
    _ensure_available(name)
    duplicate = db.scalar(
        select(EgressCommandRule).where(
            EgressCommandRule.tool_name == name,
            EgressCommandRule.command_prefix == prefix,
        )
    )
    if duplicate is not None:
        raise AppError(
            ErrorCode.CONFLICT,
            "动态出口命令规则已存在",
            status_code=409,
        )
    row = EgressCommandRule(
        tool_name=name,
        command_prefix=prefix,
        allowlist=",".join(normalized),
        enabled=enabled,
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        action="egress.command_rule.create",
        actor=actor,
        reason="创建动态出口命令规则",
        row=row,
    )
    db.commit()
    db.refresh(row)
    return row


def update_rule(
    db: Session,
    *,
    rule_id: str,
    allowlist: list[str] | None,
    enabled: bool | None,
    actor: str,
) -> EgressCommandRule:
    row = db.get(EgressCommandRule, rule_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "动态出口命令规则不存在", status_code=404)
    _ensure_available(row.tool_name)
    if allowlist is not None:
        normalized = _validate_allowlist(row.tool_name, _normalize_allowlist(allowlist))
        row.allowlist = ",".join(normalized)
    if enabled is not None:
        row.enabled = enabled
    if allowlist is not None or enabled is not None:
        db.flush()
        _audit(
            db,
            action="egress.command_rule.update",
            actor=actor,
            reason="更新动态出口命令规则",
            row=row,
        )
        db.commit()
        db.refresh(row)
    return row


def delete_rule(db: Session, *, rule_id: str, actor: str) -> None:
    row = db.get(EgressCommandRule, rule_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "动态出口命令规则不存在", status_code=404)
    _audit(
        db,
        action="egress.command_rule.delete",
        actor=actor,
        reason="删除动态出口命令规则",
        row=row,
    )
    db.delete(row)
    db.commit()


def load_enabled_command_entries(tool_name: str) -> list[dict]:
    """读取当前租户下该工具启用的动态规则，供进程内策略计算使用。"""
    try:
        with SessionLocal() as db:
            rows = list(
                db.scalars(
                    select(EgressCommandRule)
                    .where(
                        EgressCommandRule.tool_name == tool_name,
                        EgressCommandRule.enabled.is_(True),
                    )
                    .order_by(EgressCommandRule.command_prefix)
                ).all()
            )
    except SQLAlchemyError as exc:
        raise AppError(
            ErrorCode.EXECUTOR_ERROR,
            "读取动态出口命令规则失败",
            status_code=500,
        ) from exc
    return [{"prefix": row.command_prefix, "allowlist": row.allowlist} for row in rows]
