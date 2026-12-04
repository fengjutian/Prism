"""Agent 域：资源本体 + 会话集合。

`router` 是对外暴露的唯一入口；`app/api/router.py` 只认这个名字。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.contracts import COMMON_ERRORS
from app.api.deps import get_principal
from app.api.v1.agents import conversations, crud

router = APIRouter(
    prefix="/api/v1",
    responses=COMMON_ERRORS,
    dependencies=[Depends(get_principal)],
)

router.include_router(crud.router)
router.include_router(conversations.router)
