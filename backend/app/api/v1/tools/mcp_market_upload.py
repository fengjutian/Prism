"""MCP 服务器市场包上传（multipart）。

单独成一个模块的原因和 `plugin_market_upload.py` 一样：`UploadFile` / `File(...)`
会让 FastAPI 在**注册路由时**就要求 `python-multipart`。把它留在
`mcp_routes.py` 里，一次依赖未同步的升级会让整个应用起不来——
代价与「上传功能不可用」完全不成比例。

所以这里按依赖是否存在，在 `main.py` 里二选一注册：

- 装了 `python-multipart` → 真正的上传路由；
- 没装 → 一个明确返回 501 的占位路由，其余接口不受影响。

**权限：平台超管专用。** 一条 `mcp.json` 里的 `command` 就是一次任意进程启动，
把包投进市场等于把任意代码放到宿主上跑——所以「浏览市场」是只读的，
「往市场里投放」不是。与 `app/services/integrations/mcp_market.py` 的模块说明同一条论证。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_db, get_principal, principal_actor, require_platform_admin
from app.core.errors import AppError, ErrorCode
from app.core.security import Principal
from app.schemas.dto import ErrorEnvelope, McpMarketEntryRead
from app.services.audit.service import AuditService
from app.services.integrations import mcp_market

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    409: {"model": ErrorEnvelope, "description": "已存在同名服务器"},
    413: {"model": ErrorEnvelope, "description": "包太大"},
    422: {"model": ErrorEnvelope, "description": "包不合法"},
}

router = APIRouter(prefix="/api/v1/mcp", tags=["mcp"], dependencies=[Depends(get_principal)])

unavailable_router = APIRouter(prefix="/api/v1/mcp", tags=["mcp"], dependencies=[Depends(get_principal)])


@router.post(
    "/market/upload",
    response_model=McpMarketEntryRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
async def upload_market_package(
    file: UploadFile = File(...),
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """上传一个 zip MCP 服务器包到市场目录。**平台超管专用。**

    包里要有 `mcp.json`（可以放在包根目录或它的一层子目录里）。
    上传只是**进了市场**，服务器还不会被执行——安装（复制进受管目录）
    是另一次操作。
    """
    data = await file.read()
    entry = mcp_market.publish_package(data, file.filename or "")
    AuditService(db).record(
        action="mcp.market.publish",
        actor=principal_actor(principal),
        resource=f"mcp:{entry.name}",
        decision="allow",
        reason="上传 MCP 服务器包到市场",
        detail={"server": entry.name},
    )
    db.commit()
    return McpMarketEntryRead(**entry.to_read())


@unavailable_router.post(
    "/market/upload",
    status_code=status.HTTP_501_NOT_IMPLEMENTED,
    responses=_ERRORS,
)
async def upload_market_package_unavailable(
    principal: Principal = Depends(require_platform_admin),
):
    """依赖缺失时的占位：明确告诉调用方缺什么。"""
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "服务端未安装 python-multipart，无法上传 MCP 服务器包（pip install -r requirements.txt 修复）",
        status_code=501,
    )
