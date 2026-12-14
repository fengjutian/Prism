"""数据分级配置接口（V0.5）。

## 只做两件事

1. **读**：把生效中的分级配置、级别定义与外发矩阵一次性返回，并说明每个键
   的生效来源（env / tenant / default）。「界面改了为什么没生效」几乎都是
   环境变量把值钉死了，把来源直接返回出去比写一段文档有效。
2. **写**：改租户级的 `sensitivity_enabled` / `default_sensitivity`。

## 为什么写依赖运行时配置

这两个键都走 `core/runtime_config.py` 的三层解析（显式环境变量 → 租户级覆盖 →
默认值），值**加密落库**在 `runtime_settings` 表里。租户级覆盖的前提是
`RUNTIME_SETTINGS_ENABLED=true`；没开时写入会失败，因为写进去也不会被读取层采用
——报一个明确的 404 比让用户对着一个"改了没用"的开关猜更诚实。

外发矩阵（目的地 × 级别）在 `DATA_EGRESS_ALLOWLIST` 里，属于**进程级**配置：
它决定的是「这台机器能把数据发到哪」，跨租户共享同一份字典。
因此本接口只读不写，改动走环境变量 + 重启，与现有外发白名单一致。
"""

from __future__ import annotations

from datetime import timedelta
from hashlib import sha256
from typing import cast

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.core import runtime_config
from app.core.security import READ, WRITE_POLICY, Principal
from app.core.tenancy import current_tenant
from app.db.session import get_db
from app.models.entities import AuditLog, now_utc
from app.schemas.common import SensitivityLevel
from app.schemas.dto import (
    ConfidentialitySettingsRead,
    ConfidentialitySettingsUpdate,
    EgressDestinationRead,
    ErrorEnvelope,
    FlowReportAction,
    FlowReportDestination,
    FlowReportLevel,
    FlowReportRead,
    SensitivityLevelRead,
)
from app.services.governance import classifier, data_egress, sensitivity
from app.services.operations.runtime_settings import RuntimeSettingService

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "运行时配置功能未启用"},
    422: {"model": ErrorEnvelope, "description": "参数不合法"},
}

router = APIRouter(
    prefix="/api/v1",
    tags=["confidentiality"],
    dependencies=[Depends(get_principal)],
)

# 本接口负责的两个键。都由运行时配置白名单管理，不在这里另存一份。
_SETTING_KEYS = ("sensitivity_enabled", "default_sensitivity", "sensitivity_l4_download")


def _read_settings(db: Session) -> ConfidentialitySettingsRead:
    resolved = {key: runtime_config.resolve(key, db=db) for key in _SETTING_KEYS}
    rules = data_egress.rules_for(current_tenant())
    return ConfidentialitySettingsRead(
        enabled=bool(resolved["sensitivity_enabled"].value),
        default_sensitivity=cast(
            SensitivityLevel, sensitivity.normalize_or(resolved["default_sensitivity"].value, sensitivity.LOWEST)
        ),
        l4_download_enabled=bool(resolved["sensitivity_l4_download"].value),
        sources={key: item.source for key, item in resolved.items()},
        levels=[
            SensitivityLevelRead(code=cast(SensitivityLevel, level), name=sensitivity.LABELS[level], rank=rank)
            for rank, level in enumerate(sensitivity.LEVELS)
        ],
        # 只暴露结构化结果，不暴露原始 JSON：矩阵里可能还有别的租户的条目。
        egress=[
            EgressDestinationRead(target=rule.target, max_sensitivity=cast(SensitivityLevel, rule.max_sensitivity))
            for rule in rules
        ],
    )


@router.get(
    "/confidentiality/settings",
    response_model=ConfidentialitySettingsRead,
    responses=_ERRORS,
    summary="数据分级配置",
)
def read_confidentiality_settings(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return _read_settings(db)


@router.put(
    "/confidentiality/settings",
    response_model=ConfidentialitySettingsRead,
    responses=_ERRORS,
    summary="更新数据分级配置",
)
def update_confidentiality_settings(
    payload: ConfidentialitySettingsUpdate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    """写入租户级覆盖，改完立即生效。

    值类型与取值由运行时配置白名单校验（`sensitivity_enabled` 是布尔，
    `default_sensitivity` 只接受 L1–L4），非法值 422 并留 deny 审计。
    """
    if not runtime_config.enabled():
        from app.core.errors import AppError, ErrorCode

        raise AppError(
            ErrorCode.NOT_FOUND,
            "运行时配置管理未启用（需要 RUNTIME_SETTINGS_ENABLED=true），无法保存分级配置",
            status_code=404,
        )

    service = RuntimeSettingService(db)
    values: dict[str, object] = {}
    if payload.enabled is not None:
        values["sensitivity_enabled"] = payload.enabled
    if payload.default_sensitivity is not None:
        values["default_sensitivity"] = payload.default_sensitivity
    if payload.l4_download_enabled is not None:
        values["sensitivity_l4_download"] = payload.l4_download_enabled
    for key, value in values.items():
        service.upsert(key=key, value=value, actor=principal_actor(principal))
    return _read_settings(db)


# 报表统计的动作：外发放行/拒绝、下载。级别从审计 detail 里取，
# 取不到就按 L1（这些事件在引入分级之前写入，那时还没有级别）。
_FLOW_ACTIONS = ("egress.allow", "egress.deny", "artifact.download")


@router.get(
    "/confidentiality/flow-report",
    response_model=FlowReportRead,
    responses=_ERRORS,
    summary="数据流向报表",
)
def read_flow_report(
    days: int = Query(30, ge=1, le=365),
    _principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    """按级别/动作聚合最近 N 天的外发与下载。

    **聚合在应用层做**：`detail` 是 JSON 列，SQLite 与 PostgreSQL 的 JSON 查询语法
    不一致，为一份低频报表写两套 SQL 不值得；审计量级也远没到需要下推的程度。

    权限用 admin（`write:policy`）：报表本身不含内容，但"机密数据去过哪些目的地、
    被拒了几次"是敏感的运营信息，不该对所有 viewer 开放。

    只统计**已分级**的事件；分级关闭期间产生的审计没有 `sensitivity` 字段，
    按 L1 计入，并在 totals 里如实反映。
    """
    cutoff = now_utc() - timedelta(days=days)
    rows = db.scalars(
        select(AuditLog).where(
            AuditLog.action.in_(_FLOW_ACTIONS),
            AuditLog.created_at >= cutoff,
        )
    ).all()

    totals = {"allow": 0, "deny": 0}
    by_level: dict[str, dict[str, int]] = {}
    by_action: dict[str, dict[str, int]] = {}
    by_destination: dict[str, dict[str, int]] = {}
    for row in rows:
        decision = "deny" if row.decision == "deny" else "allow"
        detail = row.detail or {}
        level = sensitivity.normalize_or(detail.get("sensitivity"), sensitivity.LOWEST)
        totals[decision] += 1
        by_level.setdefault(level, {"allow": 0, "deny": 0})[decision] += 1
        by_action.setdefault(row.action, {"allow": 0, "deny": 0})[decision] += 1
        # 目的地只以哈希形式落库（审计不存完整 URL 的原文），
        # 报表再按当前白名单把哈希映射回目标；映射不到的就是已移除的目的地。
        digest = detail.get("destination_hash")
        if digest:
            by_destination.setdefault(str(digest), {"allow": 0, "deny": 0})[decision] += 1

    # 用**当前**白名单做映射：历史上批准过、后来被撤掉的目的地会落进「已移除」。
    targets = {
        sha256(rule.target.encode()).hexdigest(): rule.target for rule in data_egress.rules_for(current_tenant())
    }

    return FlowReportRead(
        days=days,
        totals=totals,
        by_level=[
            FlowReportLevel(
                level=cast(SensitivityLevel, level),
                allow=by_level.get(level, {}).get("allow", 0),
                deny=by_level.get(level, {}).get("deny", 0),
            )
            for level in sensitivity.LEVELS
        ],
        by_action=[
            FlowReportAction(action=action, allow=counts["allow"], deny=counts["deny"])
            for action, counts in sorted(by_action.items())
        ],
        by_destination=[
            FlowReportDestination(
                target=targets.get(digest),
                allow=counts["allow"],
                deny=counts["deny"],
            )
            for digest, counts in sorted(
                by_destination.items(), key=lambda item: -(item[1]["allow"] + item[1]["deny"])
            )
        ],
    )


class SuggestRequest(BaseModel):
    name: str = ""
    text: str = Field(default="", max_length=100_000)


@router.post(
    "/confidentiality/suggest",
    include_in_schema=False,
    summary="规则/LLM 分级建议（P2；不进 OpenAPI）",
)
async def suggest_level(
    payload: SuggestRequest,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """只给建议，不写库；`SENSITIVITY_CLASSIFIER=llm` 时走模型，失败回退规则。"""
    return await classifier.classify(db, principal, name=payload.name, text=payload.text)
