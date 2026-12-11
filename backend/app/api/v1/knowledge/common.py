"""知识库路由共用的分页常量与错误响应。

三个路由模块（知识库、文档、文件夹）拆开之后仍要返回同一套错误契约，
常量放这里，避免三处各写一份、改一处漏两处。
"""

from app.api.contracts import ResponsesSpec
from app.schemas.dto import ErrorEnvelope

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
}
