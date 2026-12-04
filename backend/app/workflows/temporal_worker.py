"""Temporal worker：把工作流的每一步注册成 Activity。

**需要真实 Temporal 服务才能运行**：

```bash
temporal server start-dev
WORKFLOW_BACKEND=temporal python -m app.workflows.temporal_worker
```

本仓没有在真实 Temporal 上验证过这条路径（见 docs/features/workflows/durable-workflows.md）。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from app.core.config import settings
from app.core.logging import configure_logging
from app.workflows import execution

logger = logging.getLogger(__name__)

try:  # pragma: no cover - 可选依赖
    from temporalio import activity, workflow
    from temporalio.client import Client
    from temporalio.common import RetryPolicy
    from temporalio.worker import Worker
except ImportError:  # pragma: no cover
    activity = None  # type: ignore[assignment]
    workflow = None  # type: ignore[assignment]
    Client = None  # type: ignore[assignment]
    RetryPolicy = None  # type: ignore[assignment]
    Worker = None  # type: ignore[assignment]


def _require_temporal() -> None:
    if activity is None:
        raise SystemExit("需要安装 temporalio：pip install temporalio")


if activity is not None:  # pragma: no cover - 需要真实服务

    @activity.defn(name="advance_workflow_step")
    async def advance_workflow_step(execution_id: str) -> dict:
        """执行工作流的一步。

        整个 `respond` 步骤（一次模型调用 + 工具循环）在**一个 Activity** 里跑，
        所以 Activity 的超时必须覆盖模型调用的最坏耗时。重试会重新进入这一步，
        但 `execution.advance` 的幂等检查会避免重复调用模型。
        """
        return await asyncio.to_thread(execution.advance, execution_id)

    @workflow.defn(name="AgentRunWorkflow")
    class AgentRunWorkflow:
        @workflow.run
        async def run(self, execution_id: str) -> dict:
            result: dict = {"status": "pending", "step": 0}
            for _ in range(8):
                result = await workflow.execute_activity(
                    advance_workflow_step,
                    execution_id,
                    start_to_close_timeout=timedelta(minutes=5),
                    retry_policy=RetryPolicy(maximum_attempts=3),
                )
                if result.get("status") in execution.TERMINAL:
                    break
            return result


async def main() -> None:  # pragma: no cover - 需要真实服务
    _require_temporal()
    configure_logging()
    client = await Client.connect(
        settings.temporal_host, namespace=settings.temporal_namespace
    )
    worker = Worker(
        client,
        task_queue=settings.temporal_task_queue,
        workflows=[AgentRunWorkflow],
        activities=[advance_workflow_step],
    )
    logger.info(
        "temporal worker started",
        extra={
            "fields": {
                "host": settings.temporal_host,
                "queue": settings.temporal_task_queue,
            }
        },
    )
    await worker.run()


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(main())
