"""会话域：本体 + 分叉 + 消息（同步 / SSE）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.contracts import COMMON_ERRORS
from app.api.deps import get_principal
from app.api.v1.conversations import canvas, controls, crud, fork, messages, outbox, text_assist

router = APIRouter(
    prefix="/api/v1",
    responses=COMMON_ERRORS,
    dependencies=[Depends(get_principal)],
)

router.include_router(crud.router)
router.include_router(canvas.router)
router.include_router(controls.router)
router.include_router(outbox.router)
router.include_router(fork.router)
router.include_router(messages.router)
router.include_router(text_assist.router)
