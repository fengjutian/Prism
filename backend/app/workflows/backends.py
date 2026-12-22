"""工作流后端：进程内（默认）与 Temporal。

**工作流代码不认识后端。** `execution.advance()` 只做「执行下一步」，
谁循环调用它由后端决定：

- `in_process`：在当前进程里同步跑到结束（默认，零外部依赖）；
- `temporal`：把每一步交给 Temporal 的 Activity，由服务端负责重试与恢复。

默认选进程内，是因为引入 Temporal = 引入一个必须常驻的服务 + 数据库。
没有它的时候，`/workflows/...` 仍然可用、仍然会在每一步提交状态——
只是「进程崩了」之后需要有人调用 resume，而不是服务端自动续跑。
"""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from importlib import import_module
from typing import Protocol

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.workflows import execution

_load_client = partial(import_module, "temporalio.client")


logger = logging.getLogger(__name__)

BACKEND_IN_PROCESS = "inprocess"
BACKEND_TEMPORAL = "temporal"
BACKENDS = (BACKEND_IN_PROCESS, BACKEND_TEMPORAL)


class WorkflowBackend(Protocol):
    name: str

    async def start(self, execution_id: str) -> None: ...


class InProcessBackend:
    """在当前进程里跑完。适合单实例部署与测试。"""

    name = BACKEND_IN_PROCESS

    async def start(self, execution_id: str) -> None:
        await asyncio.to_thread(execution.run_to_completion, execution_id)


class TemporalBackend:
    """把执行交给 Temporal。

    `temporalio` 是可选依赖：没装或连不上时给出可读错误，而不是在 import 阶段
    把整个应用打挂。
    """

    name = BACKEND_TEMPORAL

    async def start(self, execution_id: str) -> None:
        try:
            Client = _load_client().Client
        except ImportError as exc:  # pragma: no cover - 取决于部署环境
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                "WORKFLOW_BACKEND=temporal 需要安装 temporalio：pip install temporalio",
                status_code=503,
            ) from exc

        try:
            client = await Client.connect(settings.temporal_host, namespace=settings.temporal_namespace)
            await client.start_workflow(
                "AgentRunWorkflow",
                execution_id,
                id=f"agent-run-{execution_id}",
                task_queue=settings.temporal_task_queue,
            )
        except AppError:
            raise
        except Exception as exc:  # pragma: no cover - 需要真实服务
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                f"无法连接 Temporal（{settings.temporal_host}）：{exc}",
                status_code=503,
            ) from exc


def get_backend() -> WorkflowBackend:
    name = (settings.workflow_backend or BACKEND_IN_PROCESS).strip().lower()
    if name == BACKEND_TEMPORAL:
        return TemporalBackend()
    if name == BACKEND_IN_PROCESS:
        return InProcessBackend()
    raise AppError(
        ErrorCode.INTERNAL_ERROR,
        f"未知的 WORKFLOW_BACKEND：{name}（只支持 {' / '.join(BACKENDS)}）",
        status_code=503,
    )


async def start_safely(execution_id: str) -> None:
    """后台启动：任何失败都写回执行记录，而不是只留在服务器日志里。

    后台任务已经在响应之后了，抛异常没人接——把状态落到 DB 才能让调用方看见。
    """
    try:
        await get_backend().start(execution_id)
    except Exception as exc:
        logger.exception("workflow start failed", extra={"fields": {"execution_id": execution_id}})
        await asyncio.to_thread(
            execution.mark_failed, execution_id, "backend_unavailable", f"工作流后端不可用：{exc}"
        )
