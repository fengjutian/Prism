"""Response declarations shared by workflow route modules."""

from app.api.contracts import ResponsesSpec
from app.schemas.dto import ErrorEnvelope

WORKFLOW_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "状态冲突"},
    422: {"model": ErrorEnvelope, "description": "工作流定义不合法"},
    503: {"model": ErrorEnvelope, "description": "工作流后端不可用"},
}
