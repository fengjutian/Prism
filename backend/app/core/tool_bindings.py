"""One limit for persisted tool selections. Reading a template never truncates it."""
from collections.abc import Sequence

from app.core.config import settings
from app.core.errors import AppError, ErrorCode


def check_binding_count(names: Sequence[str]) -> None:
    limit = settings.agent_tool_binding_limit
    count = len(set(names))
    if count > limit:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"工具绑定数量 {count} 超过上限 {limit}，未保存更改。",
            status_code=422,
            details={"count": count, "limit": limit},
        )

