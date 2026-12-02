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
    if settings.model_provider != "openai_compatible":
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            "模型目录需要 MODEL_PROVIDER=openai_compatible",
            status_code=424,
        )

    return await discover_connection(openai_connection(), transport)


async def discover_connection(connection: ModelConnection, transport: httpx.AsyncBaseTransport | None = None) -> list[str]:
    try:
        async with httpx.AsyncClient(timeout=connection.timeout, transport=transport) as client:
            response = await client.get(connection.url("models"), headers=connection.headers)
            response.raise_for_status()
        catalog = _ModelCatalog.model_validate_json(response.content)
    except httpx.TimeoutException as exc:
        raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, "模型目录请求超时", status_code=504) from exc
    except (httpx.HTTPError, httpx.InvalidURL, ValidationError) as exc:
        raise AppError(
            ErrorCode.MODEL_PROVIDER_ERROR, "无法读取模型目录", status_code=502
        ) from exc
    return sorted({model_id for entry in catalog.data if (model_id := entry.id.strip())})
