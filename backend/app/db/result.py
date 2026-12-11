"""UPDATE / DELETE 的影响行数。

SQLAlchemy 2.0 把 `Session.execute()` 静态声明为返回 `Result`，但 DML 在运行时
拿到的是 `CursorResult`——`rowcount` 只在后者上，于是每个调用点都得先收窄一次。

条件 UPDATE 抢占是本项目的核心并发原语（配额预占、审批状态机、索引任务领取、
语义缓存清理都靠它判断「我是不是抢到了」），因此把收窄集中在这里，而不是在
十几个调用点各写一个 `# type: ignore`：类型检查仍然有效，且语义只有一处解释。

注意：`rowcount` 对 INSERT / SELECT 没有意义（驱动通常返回 -1），只用于 UPDATE /
DELETE。
"""

from __future__ import annotations

from typing import Any, cast

from sqlalchemy import CursorResult, Result


def affected_rows(result: Result[Any]) -> int:
    """UPDATE / DELETE 实际影响的行数。"""
    return cast(CursorResult[Any], result).rowcount
