from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, JsonValue, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent, Conversation, Message
from app.services.governance import abac

router = APIRouter(prefix="/conversations/{conversation_id}/controls")


class CheckStep(BaseModel):
    action: Literal["click", "observe", "escape"]
    target: str = Field(default="", max_length=160)
    selector: str = Field(min_length=1, max_length=160)
    state: Literal["visible", "hidden", "focused"]


class Controls(BaseModel):
    task_scope: dict[str, dict[str, JsonValue]] | None = Field(default=None, max_length=256)
    check_steps: list[CheckStep] = Field(default_factory=list, max_length=8)
    independent_review: bool = False
    project_mode: bool = False
    unattended: bool = False
    rollback_files_on_failure: bool = False
    continuations: int = Field(default=0, ge=0, le=5)
    temporary: bool = False
    excluded: list[str] = Field(default_factory=list, max_length=500)
    seconds: int = Field(default=0, ge=0, le=86400)
    calls: int = Field(default=0, ge=0, le=1000)
    turns: int = Field(default=0, ge=0, le=500)
    test_script: str = Field(default="", pattern="^(test|check|build)?$")
    test_files: list[str] = Field(default_factory=list, max_length=128)

    @model_validator(mode="after")
    def project_files(self):
        if any(s.action == "click" and not s.target.strip() for s in self.check_steps):
            raise ValueError("点击步骤需要指定目标元素")
        if self.test_script and "package.json" not in self.test_files:
            raise ValueError("自动验收需要根目录 package.json")
        for path in self.test_files:
            if (
                len(path) > 320
                or ":" in path
                or "\\" in path
                or any(ord(c) < 32 for c in path)
                or any(p.strip() in {"", ".", ".."} for p in path.split("/"))
            ):
                raise ValueError("请使用项目内相对路径")
        return self


@router.get("", response_model=Controls)
def read_controls(
    conversation_id: str, principal: Principal = Depends(require_permission(READ)), db: Session = Depends(get_db)
):
    chat = get_or_404(db, Conversation, conversation_id, "Conversation")
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=chat)
    return Controls(**(chat.chat_controls or {}))


@router.get("/plan")
def saved_plan(
    conversation_id: str, principal: Principal = Depends(require_permission(READ)), db: Session = Depends(get_db)
):
    chat = get_or_404(db, Conversation, conversation_id, "Conversation")
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=chat)
    return {"todos": chat.todos or []}


@router.put("", response_model=Controls)
def write_controls(
    conversation_id: str,
    payload: Controls,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    chat = get_or_404(db, Conversation, conversation_id, "Conversation")
    abac.enforce(db, principal, action="write", resource_type="conversation", resource=chat)
    agent = get_or_404(db, Agent, chat.agent_id, "Agent")
    abac.enforce_agent_use(db, principal, agent=agent)
    if payload.excluded:
        found = set(
            db.scalars(
                select(Message.id).where(Message.conversation_id == chat.id, Message.id.in_(payload.excluded))
            )
        )
        if found != set(payload.excluded):
            raise AppError(ErrorCode.VALIDATION_ERROR, "消息不属于当前会话", status_code=422)
    chat.chat_controls = payload.model_dump()
    db.commit()
    return payload
