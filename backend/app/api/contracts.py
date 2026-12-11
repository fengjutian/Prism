"""路由层公共响应契约。

`responses=` 里写什么，`/docs` 与生成的客户端类型就长什么样。这些表以前散在
业务模块里各自复制（`routes.py` 一份、`tool_routes.py` 两份），结果「404 的描述
是什么」取决于你在读哪个文件。现在只有一份，新增端点从 here 取。

错误信封本身由 `app/api/error_handlers.py` 渲染，这里只管**声明**。
"""

from __future__ import annotations

from typing import Any

from app.schemas.dto import ErrorEnvelope

#: 路由 `responses=` 的类型别名。
#:
#: FastAPI 的签名要的是 `dict[int | str, dict[str, Any]]`，而模块里直接写
#: `_ERRORS = {404: {"model": ..., "description": ...}}` 会被 mypy 推成
#: `dict[int, dict[str, object]]`——dict 的值类型不协变，于是每一处
#: `responses=_ERRORS` 都报一条 arg-type。给字面量标上这个别名即可，
#: 不改变任何运行时行为。新增模块请照此标注。
ResponsesSpec = dict[int | str, dict[str, Any]]

#: 所有端点都可能返回的通用错误（422 校验失败 / 500 内部错误）。
COMMON_ERRORS: dict[int | str, dict] = {
    422: {"model": ErrorEnvelope, "description": "请求参数校验失败"},
    500: {"model": ErrorEnvelope, "description": "服务器内部错误"},
}

#: 按 id 取资源。
NOT_FOUND_ERRORS: dict[int | str, dict] = {404: {"model": ErrorEnvelope, "description": "资源不存在"}}

#: 创建 / 注册类端点的冲突语义。
CONFLICT_ERRORS: dict[int | str, dict] = {
    **NOT_FOUND_ERRORS,
    409: {"model": ErrorEnvelope, "description": "资源冲突"},
}

#: 调用模型的端点：除了资源不存在，还可能是模型没配、上游报错或超时。
MODEL_ERRORS: dict[int | str, dict] = {
    **NOT_FOUND_ERRORS,
    424: {"model": ErrorEnvelope, "description": "模型未配置"},
    502: {"model": ErrorEnvelope, "description": "模型服务错误"},
    504: {"model": ErrorEnvelope, "description": "模型服务超时"},
}

#: 受控调用工具：执行器不可用与执行超时是两类独立故障。
INVOKE_ERRORS: dict[int | str, dict] = {
    **CONFLICT_ERRORS,
    501: {"model": ErrorEnvelope, "description": "执行器不可用"},
    504: {"model": ErrorEnvelope, "description": "工具执行超时"},
}
