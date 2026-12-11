"""版本信息与更新检查接口。

只读端点，不做任何写操作：告诉运维「现在跑的是什么版本、有没有新版本」，
**怎么升级**始终是运维自己的事（docker 拉新镜像 / 源码 `git pull`）。

这两个端点在 `/api/v1` 下，因此**需要鉴权**——
版本号与 commit 属于部署信息，不该匿名可读。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, require_permission
from app.core.security import READ, Principal
from app.core.version import check_update, current_version
from app.schemas.dto import ErrorEnvelope
from app.schemas.version_dto import UpdateCheckRead, VersionRead
from app.services.tooling.builtin.backend_status import backend_status

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
}

router = APIRouter(
    prefix="/api/v1",
    tags=["version"],
    dependencies=[Depends(get_principal)],
)


@router.get("/version", response_model=VersionRead, responses=_ERRORS)
def read_version(_principal: Principal = Depends(require_permission(READ))):
    """现在跑的这个版本的全部信息。

    取不到 git commit、也没注入构建期版本号时，`commit` 返回 `"unknown"`——
    **不是错误**：镜像里没有 `.git` 是常态。
    """
    return VersionRead(**current_version())


@router.get("/desktop/backend-status", responses=_ERRORS)
def read_backend_status(_principal: Principal = Depends(require_permission(READ))):
    return backend_status()


@router.get("/version/update", response_model=UpdateCheckRead, responses=_ERRORS)
def read_update_status(_principal: Principal = Depends(require_permission(READ))):
    """有没有新版本。

    更新检查**默认关闭**；关闭时返回 `checked=False`。
    外网不通时降级成「无法检查」，不报错——更新检查失败不该影响平台。
    """
    return UpdateCheckRead(**check_update())
