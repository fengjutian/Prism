"""降级登记表接口。

只读、不发外部请求：回答「这台部署现在有哪些能力是降级的、为什么、怎么补」。

**不放进 `/health`**：健康检查的语义是「进程能不能服务请求」，一个没装 Pillow
的实例照样健康。把能力缺失混进健康检查，会让编排系统去重启一个没病的容器。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, require_permission
from app.core.security import READ, Principal
from app.schemas.degradation_dto import DegradationReportRead
from app.schemas.dto import ErrorEnvelope
from app.services.operations.degradations import snapshot

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
}

router = APIRouter(
    prefix="/api/v1",
    tags=["operations"],
    dependencies=[Depends(get_principal)],
)


@router.get(
    "/operations/degradations",
    response_model=DegradationReportRead,
    responses=_ERRORS,
)
def read_degradations(_principal: Principal = Depends(require_permission(READ))):
    """当前部署级降级快照。

    `status` 四态：`available` / `degraded`（缺依赖或配置）/ `disabled`（刻意关闭）/
    `unknown`（探测本身失败）。只有 `degraded` 需要动作。
    """
    return DegradationReportRead(**snapshot())
