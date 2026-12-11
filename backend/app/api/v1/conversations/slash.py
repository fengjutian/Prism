"""斜杠命令：命令目录与只读命令的执行。

见 docs/features/conversations/slash-commands.md。

目录放在服务端是为了**单一真相源**：前端菜单、`/help` 的输出、
将来的 webhook 通道与 CLI 读的是同一份，不会各自漂移。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.schemas.dto import (
    ErrorEnvelope,
    SlashCommandListRead,
    SlashCommandRead,
    SlashExecuteRequest,
    SlashExecuteResult,
)
from app.services.audit.service import AuditService
from app.services.conversations import slash as slash_service

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    422: {"model": ErrorEnvelope, "description": "参数不合法"},
}

router = APIRouter(prefix="/api/v1", tags=["slash"], dependencies=[Depends(get_principal)])


@router.get("/slash/commands", response_model=SlashCommandListRead, responses=_ERRORS)
def list_commands(
    _principal: Principal = Depends(require_permission(READ)),
):
    """全部可用命令。

    `action` 区分「前端执行」与「服务端执行」——调用方据此决定
    是在本地处理还是回服务端。
    """
    specs = slash_service.list_specs()
    return SlashCommandListRead(
        commands=[
            SlashCommandRead(
                name=spec.name,
                command=spec.command,
                aliases=list(spec.aliases),
                usage=spec.usage,
                description=spec.description,
                category=spec.category,
                action=spec.action,
                handler=spec.handler,
            )
            for spec in specs
        ]
    )


@router.post(
    "/slash/execute",
    response_model=SlashExecuteResult,
    responses=_ERRORS,
)
async def execute_command(
    payload: SlashExecuteRequest,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """执行一条**服务端**斜杠命令。

    `/compact` 会调用一次模型，因此要求 `write:agents`；其余只读命令不调模型。
    客户端命令（新建会话、切模式等）不在这里执行——它们走各自的 REST 接口。
    """
    spec = slash_service.spec_for(payload.command)
    if spec is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"未知命令：/{payload.command.strip().lstrip('/')}",
            status_code=404,
            details={"command": payload.command},
        )

    if spec.write and not principal.can(WRITE_AGENTS):
        raise AppError(
            ErrorCode.FORBIDDEN,
            f"命令 {spec.command} 需要 write:agents 权限（会写数据或调用模型）",
            status_code=403,
            details={"command": spec.name},
        )

    title, content, data = await slash_service.execute_server_command(
        db,
        spec,
        conversation_id=payload.conversation_id,
        args=payload.args,
    )

    AuditService(db).record(
        action="slash.execute",
        actor=principal_actor(principal),
        resource=f"slash:{spec.name}",
        decision="allow",
        reason="执行斜杠命令",
        detail={"command": spec.name, "conversation_id": payload.conversation_id},
    )
    db.commit()

    return SlashExecuteResult(
        command=spec.command,
        title=title,
        content=content,
        data=data,
    )
