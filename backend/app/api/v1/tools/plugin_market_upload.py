"""插件市场包上传（multipart）。

单独成一个模块的原因和 `knowledge_upload.py` 一样：`UploadFile` / `File(...)`
会让 FastAPI 在**注册路由时**就要求 `python-multipart`。把它留在
`plugin_market_routes.py` 里，一次依赖未同步的升级会让整个应用起不来——
代价与「上传功能不可用」完全不成比例。

所以这里按依赖是否存在，在 `main.py` 里二选一注册：

- 装了 `python-multipart` → 真正的上传路由；
- 没装 → 一个明确返回 501 的占位路由，其余接口不受影响。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.v1.tools.plugin_market import _require_platform_admin
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.db.session import get_db
from app.schemas.dto import ErrorEnvelope, MarketPluginRead
from app.services.audit.service import AuditService
from app.services.integrations import plugin_market

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    409: {"model": ErrorEnvelope, "description": "已存在同名插件"},
    413: {"model": ErrorEnvelope, "description": "包太大"},
    422: {"model": ErrorEnvelope, "description": "包不合法"},
}

router = APIRouter(prefix="/api/v1", tags=["tools"], dependencies=[Depends(get_principal)])

unavailable_router = APIRouter(prefix="/api/v1", tags=["tools"], dependencies=[Depends(get_principal)])


@router.post(
    "/tools/plugins/market/upload",
    response_model=MarketPluginRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
async def upload_market_package(
    file: UploadFile = File(...),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """上传一个 zip 插件包到市场目录。**平台超管专用。**

    包里要有 `plugin.json`（可以放在包根目录或它的一层子目录里）。
    上传只是**进了市场**，插件还不会被执行——安装（复制进插件目录）
    是另一次操作。
    """
    _require_platform_admin(principal)
    data = await file.read()
    entry = plugin_market.publish_package(data, file.filename or "")
    AuditService(db).record(
        action="plugin.market.publish",
        actor=principal_actor(principal),
        resource=f"plugin:{entry.id}",
        decision="allow",
        reason="上传插件包到市场",
        detail={"plugin": entry.id, "version": entry.version},
    )
    return MarketPluginRead(**entry.to_dict())


@unavailable_router.post(
    "/tools/plugins/market/upload",
    status_code=status.HTTP_501_NOT_IMPLEMENTED,
    responses=_ERRORS,
)
async def upload_market_package_unavailable(
    principal: Principal = Depends(require_permission(READ)),
):
    """依赖缺失时的占位：明确告诉调用方缺什么。"""
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "服务端未安装 python-multipart，无法上传插件包（pip install -r requirements.txt 修复）",
        status_code=501,
    )
