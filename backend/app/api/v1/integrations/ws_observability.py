"""WebSocket request context and connection logging."""

import contextlib
import logging
import time
from collections.abc import AsyncIterator
from uuid import uuid4

from app.core.request_context import principal_key_id_var, principal_var, request_id_var, run_id_var
from app.core.tenancy import reset_tenant, set_tenant

logger = logging.getLogger("app.api.v1.integrations.ws")


@contextlib.asynccontextmanager
async def _ws_context() -> AsyncIterator[str]:
    """WS 连接自己的请求上下文。

    中间件只处理 http scope，WS 的 request_id 与租户必须自己起、自己收。
    **租户 contextvar 必须成对 reset**：不 reset 会把这条连接的租户
    带给后面的连接，ORM 租户过滤就会串租户。
    """
    request_id = f"req_{uuid4().hex}"
    request_token = request_id_var.set(request_id)
    run_token = run_id_var.set(None)
    principal_token = principal_key_id_var.set(None)
    actor_token = principal_var.set(None)
    # 每个连接从默认租户开始：即使上一条连接残留了上下文，也不会串租户。
    tenant_token = set_tenant(None)
    try:
        yield request_id
    finally:
        principal_key_id_var.reset(principal_token)
        principal_var.reset(actor_token)
        run_id_var.reset(run_token)
        reset_tenant(tenant_token)
        request_id_var.reset(request_token)


def _log_connection(path: str, status: str, started: float) -> None:
    """WS 的访问日志（中间件不覆盖 WS，只能自己写）。"""
    logger.info(
        "ws connection",
        extra={
            "fields": {
                "method": "WEBSOCKET",
                "path": path,
                "status": status,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            }
        },
    )
