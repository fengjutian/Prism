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

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.core import runtime_config
from app.core.security import READ, WRITE_POLICY, Principal
from app.core.tenancy import current_tenant
from app.db.session import get_db
from app.schemas.dto import (
    ConfidentialitySettingsRead,
    ConfidentialitySettingsUpdate,
    EgressDestinationRead,
    ErrorEnvelope,
    SensitivityLevelRead,
)
from app.services.governance import data_egress, sensitivity
from app.services.operations.runtime_settings import RuntimeSettingService

_ERRORS = {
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
_SETTING_KEYS = ("sensitivity_enabled", "default_sensitivity")


def _read_settings(db: Session) -> ConfidentialitySettingsRead:
    resolved = {key: runtime_config.resolve(key, db=db) for key in _SETTING_KEYS}
    rules = data_egress.rules_for(current_tenant())
    return ConfidentialitySettingsRead(
        enabled=bool(resolved["sensitivity_enabled"].value),
        default_sensitivity=sensitivity.normalize_or(
            resolved["default_sensitivity"].value, sensitivity.LOWEST
        ),
        sources={key: item.source for key, item in resolved.items()},
        levels=[
            SensitivityLevelRead(code=level, name=sensitivity.LABELS[level], rank=rank)
            for rank, level in enumerate(sensitivity.LEVELS)
        ],
        # 只暴露结构化结果，不暴露原始 JSON：矩阵里可能还有别的租户的条目。
        egress=[
            EgressDestinationRead(target=rule.target, max_sensitivity=rule.max_sensitivity)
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
    for key, value in values.items():
        service.upsert(key=key, value=value, actor=principal_actor(principal))
    return _read_settings(db)
