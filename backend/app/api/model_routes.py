from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import require_permission
from app.core.security import WRITE_KEYS, Principal
from app.services.model_providers.model_discovery import discover_models

router = APIRouter(prefix="/api/v1/models", tags=["models"])


class ModelDiscoveryRead(BaseModel):
    models: list[str]


@router.get("/discovery", response_model=ModelDiscoveryRead)
async def model_discovery(_principal: Principal = Depends(require_permission(WRITE_KEYS))):
    """检查已配置的模型目录是否可访问并返回模型 ID。"""
    return ModelDiscoveryRead(models=await discover_models())
