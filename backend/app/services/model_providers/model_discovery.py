"""Read the model catalog from the configured OpenAI-compatible endpoint."""

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.model_providers.model_connection import ModelConnection, openai_connection


class _ModelEntry(BaseModel):
    id: str


class _ModelCatalog(BaseModel):
    data: list[_ModelEntry]


async def discover_models(transport: httpx.AsyncBaseTransport | None = None) -> list[str]:
    if settings.model_provider == "mock":
        # mock 模式没有可探测的上游目录，但界面仍要能选到模型：
        # 它实际能应答的就是 MODEL_NAME 这一个 id。以前这里会 424，
        # 于是「MODEL_PROVIDER=mock」的部署在网页端根本发不出消息。
        return [settings.model_name]
    if settings.model_provider != "openai_compatible":
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            "模型目录需要 MODEL_PROVIDER=openai_compatible",
            status_code=424,
        )

    return await discover_connection(openai_connection(), transport)


async def discover_connection(
    connection: ModelConnection,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[str]:
    try:
        async with httpx.AsyncClient(timeout=connection.timeout, transport=transport) as client:
            response = await client.get(connection.url("models"), headers=connection.headers)
            response.raise_for_status()
        catalog = _ModelCatalog.model_validate_json(response.content)
    except httpx.TimeoutException as exc:
        raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, "模型目录请求超时", status_code=504) from exc
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in (401, 403):
            message = f"供应商拒绝读取模型目录（HTTP {status}），请检查 API Key、所属站点及权限"
        elif status in (404, 405):
            message = f"模型目录接口 GET /models 不可用（HTTP {status}），请检查 API 地址或手动填写模型 ID"
        else:
            message = f"供应商模型目录请求失败（HTTP {status}）"
        raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, message, status_code=502) from exc
    except ValidationError as exc:
        raise AppError(
            ErrorCode.MODEL_PROVIDER_ERROR,
            "供应商未返回兼容的模型目录，请检查 API 地址或手动填写模型 ID",
            status_code=502,
        ) from exc
    except httpx.InvalidURL as exc:
        raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, "模型供应商 API 地址无效", status_code=502) from exc
    except httpx.HTTPError as exc:
        raise AppError(
            ErrorCode.MODEL_PROVIDER_ERROR, "无法连接模型供应商，请检查网络或代理配置", status_code=502
        ) from exc
    return sorted({model_id for entry in catalog.data if (model_id := entry.id.strip())})
