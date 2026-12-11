"""租户级运行时配置接口。

运维在界面上改配置 → 值**加密落库** → **改完立即生效**（不必重启）。

三层结构（见 `app/core/runtime_config.py`）：

- **显式环境变量**：运维的最终控制权，界面改的值盖不过它；
- **租户级覆盖**：界面上改的，存在 `runtime_settings` 表里，热生效；
- **`Settings` 默认值**：兜底。

三条硬约束：

1. **只开放白名单里的行为参数**——凭据类键（`model_api_key` 等）走这条路一律 422，
   它们归 Secret 与供应商目录管；
2. **列表接口不给明文**，只有 `has_value`（有没有覆盖）与 `source`（生效值来自哪层）；
3. **租户隔离**：所有查询都带 `tenant_id`，跨租户看不到也改不到。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.core import runtime_config
from app.core.security import READ, WRITE_POLICY, Principal
from app.schemas.dto import ErrorEnvelope
from app.schemas.runtime_settings_dto import (
    RuntimeSettingEffectiveItem,
    RuntimeSettingItem,
    RuntimeSettingsEffectiveRead,
    RuntimeSettingsRead,
    RuntimeSettingUpdate,
)
from app.services.operations.runtime_settings import RuntimeSettingService, require_enabled

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "功能未启用或键不存在"},
    409: {"model": ErrorEnvelope, "description": "同名配置已存在"},
    422: {"model": ErrorEnvelope, "description": "键不在白名单内或取值非法"},
    503: {"model": ErrorEnvelope, "description": "未配置 SECRETS_KEY"},
}

router = APIRouter(
    prefix="/api/v1",
    tags=["runtime-settings"],
    dependencies=[Depends(get_principal)],
)


def _source_for(key: str, has_row: bool) -> str:
    """当前生效值来自哪一层。

    与 `runtime_config.resolve` 的判定顺序保持一致：显式环境变量优先于租户级覆盖。
    """
    if runtime_config.env_explicit(key):
        return runtime_config.SOURCE_ENV
    return runtime_config.SOURCE_TENANT if has_row else runtime_config.SOURCE_DEFAULT


def _item(spec: runtime_config.SettingSpec, row) -> RuntimeSettingItem:
    """列表里的一项：白名单元数据 + 存储状态。**不含值**。"""
    return RuntimeSettingItem(
        key=spec.key,
        label=spec.label,
        description=spec.description,
        value_type=spec.value_type,
        minimum=spec.minimum,
        maximum=spec.maximum,
        has_value=row is not None,
        source=_source_for(spec.key, row is not None),
        updated_by=getattr(row, "updated_by", None),
        updated_at=getattr(row, "updated_at", None),
        created_at=getattr(row, "created_at", None),
    )


@router.get("/runtime-settings", response_model=RuntimeSettingsRead, responses=_ERRORS)
def list_runtime_settings(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出白名单里的全部键与它们的存储状态（**不含值**）。"""
    require_enabled()
    service = RuntimeSettingService(db)
    rows = {row.key: row for row in service.list_rows()}
    return RuntimeSettingsRead(
        enabled=runtime_config.enabled(),
        items=[_item(spec, rows.get(spec.key)) for spec in runtime_config.WHITELIST.values()],
    )


@router.get(
    "/runtime-settings/effective",
    response_model=RuntimeSettingsEffectiveRead,
    responses=_ERRORS,
)
def read_effective_runtime_settings(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """当前**实际生效**的值：环境变量 → 租户级覆盖 → 默认值。

    白名单里只有行为参数（没有凭据类键），所以这里返回的都是数值/开关，
    不会出现任何密钥。
    """
    require_enabled()
    resolved = runtime_config.get_settings(db=db)
    return RuntimeSettingsEffectiveRead(
        items=[
            RuntimeSettingEffectiveItem(key=key, value=item.value, source=item.source)
            for key, item in resolved.items()
        ]
    )


@router.get(
    "/runtime-settings/{key}",
    response_model=RuntimeSettingItem,
    responses=_ERRORS,
)
def read_runtime_setting(
    key: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """读一个键的存储状态。键不在白名单内 → 422。"""
    require_enabled()
    spec = runtime_config.require_allowed(key)
    row = RuntimeSettingService(db).get_row(key)
    return _item(spec, row)


@router.put(
    "/runtime-settings/{key}",
    response_model=RuntimeSettingItem,
    responses=_ERRORS,
)
def write_runtime_setting(
    key: str,
    payload: RuntimeSettingUpdate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    """写入（或覆盖）一个租户级覆盖。

    值**加密落库**；列表接口只给 `has_value`，不返回明文。
    改完立即生效——读取层按租户失效缓存，不必重启。

    白名单与取值校验在服务层做（那里会为被拒的写入留审计）。
    """
    require_enabled()
    service = RuntimeSettingService(db)
    service.upsert(
        key=key,
        value=payload.value,
        actor=principal_actor(principal),
    )
    spec = runtime_config.require_allowed(key)
    return _item(spec, service.get_row(key))


@router.delete(
    "/runtime-settings/{key}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def delete_runtime_setting(
    key: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    """删除一个租户级覆盖，回到环境变量 / 默认值。不存在也算成功（幂等）。"""
    require_enabled()
    RuntimeSettingService(db).delete(key=key, actor=principal_actor(principal))
    return None
