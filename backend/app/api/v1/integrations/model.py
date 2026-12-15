from typing import Annotated

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field

from app.api.deps import require_permission, require_platform_admin
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, WRITE_KEYS, Principal
from app.services.model_providers.local_catalog import (
    FailoverPolicy,
    ProviderInput,
    ProviderRead,
    configured_failover_policy,
    default_model_source,
    effective_default_model,
    model_alias,
    provider_key,
    public_record,
    records,
    save_default_model,
    save_failover_policy,
    save_provider,
)
from app.services.model_providers.model_connection import openai_connection
from app.services.model_providers.model_discovery import discover_connection, discover_models
from app.services.model_providers.presets import load_provider_presets

router = APIRouter(prefix="/api/v1/models", tags=["models"])


class ModelDiscoveryRead(BaseModel):
    models: list[str]


class ReasoningPresetRead(BaseModel):
    # 对应 core/model_capabilities.py 里的适配器名；None 表示没有推理档位。
    adapter: str | None = None
    modes: list[str] = Field(default_factory=list)
    efforts: list[str] = Field(default_factory=list)


class ProviderPresetRead(BaseModel):
    """一个提供商预设（**不含任何凭据**）。"""

    id: str
    name: str
    base_url: str
    # 上游类型：openai_compatible / ollama / mock / anthropic
    kind: str
    # 协议：openai_chat_completions / anthropic_messages / ollama_chat
    protocol: str
    # 鉴权方式：bearer / x-api-key / none
    auth_style: str
    models: list[str]
    capabilities: dict[str, object]
    reasoning: ReasoningPresetRead


class DefaultModelRead(BaseModel):
    model: str
    # catalog：页面里设置过；env：来自 MODEL_NAME；unset：两处都为空。
    source: str


class DefaultModelInput(BaseModel):
    # 空串表示清掉目录里的设置，回落到 MODEL_NAME。
    model: str = Field(default="", max_length=120)


ProviderId = Annotated[str, Path(pattern=r"^[a-z][a-z0-9-]{0,39}$")]
PlatformAdmin = Annotated[Principal, Depends(require_platform_admin)]


@router.get("/default", response_model=DefaultModelRead)
def read_default_model(_principal: Principal = Depends(require_permission(READ))):
    """新建 Agent 时使用的默认模型（含它来自哪里，便于排查）。"""
    return DefaultModelRead(model=effective_default_model(), source=default_model_source())


@router.put("/default", response_model=DefaultModelRead)
def update_default_model(payload: DefaultModelInput, _principal: PlatformAdmin):
    """设置默认模型。传空串等于取消设置，回落到 `MODEL_NAME`。"""
    save_default_model(payload.model)
    return DefaultModelRead(model=effective_default_model(), source=default_model_source())


@router.get("/failover", response_model=FailoverPolicy)
def read_failover_policy(_principal: Principal = Depends(require_permission(READ))):
    return configured_failover_policy()


@router.put("/failover", response_model=FailoverPolicy)
def update_failover_policy(payload: FailoverPolicy, _principal: PlatformAdmin):
    return save_failover_policy(payload)


@router.get("/providers", response_model=list[ProviderRead])
def list_providers(_principal: PlatformAdmin):
    return [public_record(row) for row in records()]


@router.get("/presets", response_model=list[ProviderPresetRead])
def list_provider_presets(_principal: Principal = Depends(require_permission(READ))):
    """模型提供商预设清单。

    **只读**：里面只有地址、协议、模型 id 与默认能力，没有任何凭据。
    预设是「填表时的建议值」——真正生效的是目录库里存的那份配置。
    """
    return [ProviderPresetRead(**preset.as_dict()) for preset in load_provider_presets()]


@router.put("/providers/{provider_id}", response_model=ProviderRead)
def update_provider(provider_id: ProviderId, payload: ProviderInput, _principal: PlatformAdmin):
    return save_provider(provider_id, payload)


@router.post("/providers/{provider_id}/test", response_model=ModelDiscoveryRead)
async def test_provider(provider_id: ProviderId, _principal: PlatformAdmin):
    row = next((row for row in records() if row["id"] == provider_id), None)
    if row is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, "请先保存供应商", status_code=404)
    connection = openai_connection(base_url=row["base_url"], api_key=provider_key(row))
    return ModelDiscoveryRead(models=await discover_connection(connection))


@router.get("/enabled", response_model=ModelDiscoveryRead)
async def enabled_models(_principal: Principal = Depends(require_permission(WRITE_AGENTS))):
    configured = records()
    if not configured:
        return ModelDiscoveryRead(models=await discover_models())
    return ModelDiscoveryRead(
        models=[
            model_alias(provider.id, model)
            for row in configured
            if row["enabled"]
            for provider in [public_record(row)]
            for model in provider.models
        ]
    )


@router.get("/discovery", response_model=ModelDiscoveryRead)
async def model_discovery(_principal: Principal = Depends(require_permission(WRITE_KEYS))):
    """检查已配置的模型目录是否可访问并返回模型 ID。"""
    return ModelDiscoveryRead(models=await discover_models())
