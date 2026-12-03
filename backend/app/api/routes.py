import asyncio
import logging
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.sse import sse_event
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_key_id_var, request_id_var, run_id_var
from app.core.security import READ, WRITE_AGENTS, WRITE_POLICY, Principal
from app.services.tooling.local_directory import local_directory_grant_key
from app.db.session import SessionLocal, get_db
from app.models.entities import Agent, Conversation, KnowledgeBase, Message, RunEvent, ToolApproval
from app.schemas.dto import (
    AgentCreate,
    AgentRead,
    AgentUpdate,
    ApprovalPending,
    ConversationCreate,
    ConversationForkRequest,
    ConversationForkResult,
    ConversationRead,
    ConversationUpdate,
    ErrorEnvelope,
    MessageCreate,
    MessageRead,
    Page,
    SendMessageResponse,
)
from app.services import abac, agent_versions
from app.services.agent_runtime import AgentRuntime
from app.services.approvals import ApprovalRequired, pending_info
from app.services.audit import AuditService
from app.services.chat_attachments import prepare_message_content
from app.services.conversation_fork import fork_conversation
from app.services.conversation_modes import normalize_mode
from app.services.default_agent import ensure_default_agent
from app.services.model_providers.local_catalog import effective_default_model
from app.services.model_providers.model_connection import require_vision_model
from app.services.rate_limit import enforce_run_quota
from app.services.run_stream import get_run_hub
from app.services.secrets import assert_secrets_exist
from app.services.persona.loader import validate_persona_code
from app.services.skills import assert_skills_exist
from app.services.tooling.tool_catalog import assert_tools_exist

logger = logging.getLogger(__name__)

# 让 /docs 上的错误契约与运行时一致（见 docs/api-contract.md）。
_COMMON_ERRORS = {
    422: {"model": ErrorEnvelope, "description": "请求参数校验失败"},
    500: {"model": ErrorEnvelope, "description": "服务器内部错误"},
}
_NOT_FOUND = {404: {"model": ErrorEnvelope, "description": "资源不存在"}}
_MODEL_ERRORS = {
    **_NOT_FOUND,
    424: {"model": ErrorEnvelope, "description": "模型未配置"},
    502: {"model": ErrorEnvelope, "description": "模型服务错误"},
    504: {"model": ErrorEnvelope, "description": "模型服务超时"},
}

router = APIRouter(prefix="/api/v1", responses=_COMMON_ERRORS, dependencies=[Depends(get_principal)])

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
MAX_CONVERSATION_KNOWLEDGE_BASES = 5


def _normalize_conversation_model(raw: str | None) -> str | None:
    """会话级模型：空串视为「不覆盖」，交给 Agent（含发布快照）决定。"""
    value = (raw or "").strip()
    return value or None


def _normalize_knowledge_base_ids(db: Session, values: list[str]) -> list[str]:
    """会话绑定的知识库：去重并校验租户归属。

    不存在的 id 直接 422，而不是静默丢掉——静默会让界面显示「已挂载」，
    但模型永远检索不到，排查成本比一次报错高得多。
    """
    normalized: list[str] = []
    for raw in values:
        value = str(raw).strip()
        if not value or value in normalized:
            continue
        # 用 select 而不是 db.get：租户过滤挂在 ORM 查询上，get 可能绕过它
        exists = db.scalar(select(KnowledgeBase.id).where(KnowledgeBase.id == value))
        if exists is None:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"知识库 {value} 不存在或不属于当前租户",
                status_code=422,
                details={"knowledge_base_id": value},
            )
        normalized.append(value)
    if len(normalized) > MAX_CONVERSATION_KNOWLEDGE_BASES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"一个会话最多绑定 {MAX_CONVERSATION_KNOWLEDGE_BASES} 个知识库",
            status_code=422,
        )
    return normalized


@router.post("/agents", response_model=AgentRead, status_code=status.HTTP_201_CREATED)
def create_agent(
    payload: AgentCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    assert_skills_exist(db, payload.skill_names)
    assert_secrets_exist(db, payload.secret_names)
    data = payload.model_dump()
    data["model"] = data["model"] or effective_default_model()
    # 资源级授权的归属人：登录人优先，没有登录人时用凭据。
    data["owner_id"] = abac.owner_of(principal)
    item = Agent(**data)
    db.add(item)
    db.flush()
    # 建完就存 v1：版本列表要是一条完整的状态序列，第一版就是初始状态。
    agent_versions.create_version(
        db,
        item,
        source=agent_versions.SOURCE_AUTO,
        actor=principal_actor(principal),
    )
    AuditService(db).record(
        action="agent.create",
        actor=principal_actor(principal),
        resource=f"agent:{item.id}",
        decision="allow",
        reason="创建 Agent",
        detail={"name": item.name, "model": item.model},
    )
    db.commit()
    db.refresh(item)
    return item


@router.get("/agents", response_model=Page[AgentRead])
def list_agents(
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    ensure_default: bool = Query(
        False,
        description="该租户还没有任何 Agent 时，按需建一个默认 Agent",
    ),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    # 空租户按需建一个默认 Agent——空列表对新用户是死路。
    #
    # **必须显式传参才建**，不能无条件建：
    # ① GET 不该隐式创建资源（列表接口的语义是「列出有什么」）；
    # ② 「这个租户一个 Agent 都没有」是租户隔离测试要断言的事实，
    #    无条件建会把空租户变成非空，破坏隔离语义。
    # 建不出来也不报错（见 ensure_default_agent）：进工作区不该被默认 Agent 卡住。
    if ensure_default:
        ensure_default_agent(db)
    total = db.scalar(select(func.count()).select_from(Agent)) or 0
    items = db.scalars(
        # 用 id 兜底排序，保证分页边界稳定（created_at 可能相同）。
        select(Agent).order_by(Agent.created_at.desc(), Agent.id).limit(limit).offset(offset)
    ).all()
    if abac.has_rules(db, resource_type="agent"):
        # 规则可以匹配任意资源属性，只能在应用层逐行判定。
        # 代价是「先取全量再分页」；Agent 数量在这个量级下可接受。
        all_items = db.scalars(
            select(Agent).order_by(Agent.created_at.desc(), Agent.id)
        ).all()
        allowed = abac.visible(
            db, _principal, action="read", resource_type="agent", items=all_items
        )
        total = len(allowed)
        items = allowed[offset : offset + limit]
    return Page[AgentRead](items=items, total=total, limit=limit, offset=offset)


@router.get("/agents/{agent_id}", response_model=AgentRead, responses=_NOT_FOUND)
def get_agent(
    agent_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(
        db, principal, action="read", resource_type="agent", resource=item
    )
    return item


@router.patch("/agents/{agent_id}", response_model=AgentRead, responses=_NOT_FOUND)
def update_agent(
    agent_id: str,
    payload: AgentUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=item)
    access_changed = (
        payload.local_directory_access is not None
        and payload.local_directory_access != item.local_directory_access
    )
    if access_changed and not principal.can(WRITE_POLICY):
        raise AppError(ErrorCode.POLICY_DENIED, "修改本地目录权限需要 write:policy 权限", status_code=403)
    if access_changed:
        grant_key = None if payload.local_directory_access == "deny" else local_directory_grant_key()
        if payload.local_directory_access != "deny" and grant_key is None:
            raise AppError(ErrorCode.VALIDATION_ERROR, "请先在桌面偏好设置中选择可用的本地目录", status_code=422)
        item.local_directory_grant_key = grant_key
    if "skill_names" in payload.model_fields_set:
        assert_skills_exist(db, payload.skill_names)
    if "secret_names" in payload.model_fields_set:
        assert_secrets_exist(db, payload.secret_names)
    if "tool_names" in payload.model_fields_set:
        assert_tools_exist(db, payload.tool_names)
    # 人设代号：写了就必须是**存在**的人设（否则 422），显式 null 表示清掉人设。
    # 校验在写入前做——不存在的代号不该先进库再报错。
    if "persona_code" in payload.model_fields_set and payload.persona_code is not None:
        payload.persona_code = validate_persona_code(payload.persona_code)
    before = agent_versions.snapshot_of(item)
    before_persona = item.persona_code
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(item, key, value)
    if item.local_directory_access in {"read", "edit"}:
        item.directory_guard_enabled = True
    db.flush()
    # 保存**之后**存一版：这样最后一版就是当前状态，回滚目标就是"第 N 版"。
    # 真的没改就不存——否则一次误触的重复保存会在历史里留下一条噪声版本。
    after = agent_versions.snapshot_of(item)
    changed = agent_versions.changed_fields(before, after)
    audit_changed = [*changed, "local_directory_access"] if access_changed else changed
    if changed:
        agent_versions.create_version(
            db,
            item,
            source=agent_versions.SOURCE_AUTO,
            actor=principal_actor(principal),
        )
    AuditService(db).record(
        action="agent.update",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="修改 Agent 配置",
        # 只记改了哪些字段，不记值：审计里不该躺着完整的 prompt 正文
        detail={"changed_fields": audit_changed},
    )
    # 切换人设会**改变 Agent 的行为**，单独留一条审计：
    # 只记代号（那是公开的分类名），不记人设正文。
    if item.persona_code != before_persona:
        AuditService(db).record(
            action="agent.persona.changed",
            actor=principal_actor(principal),
            resource=f"agent:{agent_id}",
            decision="allow",
            reason="切换 Agent 人设",
            detail={
                "from": before_persona or "",
                "to": item.persona_code or "",
                # 人设只影响**之后**的消息，历史里的旧人设产物不动。
                "scope": "future-messages-only",
            },
        )
    db.commit()
    db.refresh(item)
    return item


@router.delete(
    "/agents/{agent_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_NOT_FOUND,
)
def delete_agent(
    agent_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=item)
    AuditService(db).record(
        action="agent.delete",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="删除 Agent",
        detail={"name": item.name},
    )
    db.delete(item)
    db.commit()


@router.post(
    "/agents/{agent_id}/conversations",
    response_model=ConversationRead,
    status_code=status.HTTP_201_CREATED,
)
def create_conversation(
    agent_id: str,
    payload: ConversationCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    item = Conversation(
        agent_id=agent_id,
        title=payload.title,
        mode=normalize_mode(payload.mode, default=settings.default_conversation_mode),
        model=_normalize_conversation_model(payload.model),
        knowledge_base_ids=_normalize_knowledge_base_ids(db, payload.knowledge_base_ids),
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.post(
    "/conversations/{conversation_id}/fork",
    response_model=ConversationForkResult,
    status_code=status.HTTP_201_CREATED,
    responses=_NOT_FOUND,
)
def fork_conversation_route(
    conversation_id: str,
    payload: ConversationForkRequest,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """把会话复制成分支：可从某条消息处切开，试另一条走法而不破坏原会话。"""
    conversation = get_or_404(db, Conversation, conversation_id, "Conversation")
    fork, count = fork_conversation(
        db,
        conversation,
        up_to_message_id=payload.up_to_message_id,
        title=payload.title,
    )
    AuditService(db).record(
        action="conversation.fork",
        actor=principal_actor(principal),
        resource=f"conversation:{fork.id}",
        decision="allow",
        reason="分叉会话",
        detail={"source": conversation.id, "messages": count},
    )
    db.commit()
    db.refresh(fork)
    return ConversationForkResult(conversation=fork, messages=count)


@router.get("/conversations/{conversation_id}", response_model=ConversationRead, responses=_NOT_FOUND)
def get_conversation(
    conversation_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Conversation, conversation_id, "Conversation")
    agent = db.get(Agent, item.agent_id)
    if agent is not None:
        abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    return item


@router.patch(
    "/conversations/{conversation_id}",
    response_model=ConversationRead,
    responses={**_NOT_FOUND, 422: {"model": ErrorEnvelope}},
)
def update_conversation(
    conversation_id: str,
    payload: ConversationUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Conversation, conversation_id, "Conversation")
    agent = db.get(Agent, item.agent_id)
    if agent is not None:
        abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    if payload.title is not None:
        item.title = payload.title
    if payload.mode is not None:
        item.mode = normalize_mode(payload.mode)
    if payload.model is not None:
        item.model = _normalize_conversation_model(payload.model)
    if payload.knowledge_base_ids is not None:
        item.knowledge_base_ids = _normalize_knowledge_base_ids(db, payload.knowledge_base_ids)
    db.commit()
    db.refresh(item)
    return item


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_NOT_FOUND,
)
def delete_conversation(
    conversation_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Conversation, conversation_id, "Conversation")
    agent = db.get(Agent, item.agent_id)
    if agent is not None:
        abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    AuditService(db).record(
        action="conversation.delete",
        actor=principal_actor(principal),
        resource=f"conversation:{conversation_id}",
        decision="allow",
        reason="删除会话",
        detail={"title": item.title, "agent_id": item.agent_id},
    )
    db.delete(item)
    db.commit()


@router.get(
    "/agents/{agent_id}/conversations",
    response_model=Page[ConversationRead],
    responses=_NOT_FOUND,
)
def list_conversations(
    agent_id: str,
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    total = (
        db.scalar(
            select(func.count()).select_from(Conversation).where(Conversation.agent_id == agent_id)
        )
        or 0
    )
    items = db.scalars(
        select(Conversation)
        .where(Conversation.agent_id == agent_id)
        .order_by(Conversation.updated_at.desc(), Conversation.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[ConversationRead](items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=Page[MessageRead],
    responses=_NOT_FOUND,
)
def list_messages(
    conversation_id: str,
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    conversation = get_or_404(db, Conversation, conversation_id, "Conversation")
    agent = db.get(Agent, conversation.agent_id)
    if agent is not None:
        abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    total = (
        db.scalar(
            select(func.count()).select_from(Message).where(Message.conversation_id == conversation_id)
        )
        or 0
    )
    items = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc(), Message.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[MessageRead](items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=SendMessageResponse | ApprovalPending,
    responses={
        **_MODEL_ERRORS,
        202: {"model": ApprovalPending, "description": "等待人工审批"},
    },
)
async def send_message(
    conversation_id: str,
    payload: MessageCreate,
    response: Response,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    conversation = get_or_404(db, Conversation, conversation_id, "Conversation")
    agent = db.get(Agent, conversation.agent_id)
    if agent is not None:
        abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    # 配额按密钥统计，避免单个 developer 无限制地消耗模型调用。
    enforce_run_quota(db, principal.key_id)
    prepared = await prepare_message_content(payload, db=db, conversation_id=conversation.id)
    if prepared.image_urls:
        require_vision_model(get_or_404(db, Agent, conversation.agent_id, "Agent").model)

    run_id = f"run_{uuid4().hex}"
    token = run_id_var.set(run_id)
    try:
        user_message, assistant_message = await AgentRuntime().respond(
            db, conversation, prepared.content, mode=payload.mode, image_urls=prepared.image_urls
        )
    except ApprovalRequired as exc:
        # 不是失败：用户消息、待审批记录与检查点都已落库，返回 202 让客户端去审批
        db.commit()
        response.status_code = status.HTTP_202_ACCEPTED
        approval = db.get(ToolApproval, exc.approval_id)
        if approval is not None:
            return ApprovalPending(
                run_id=exc.run_id,
                approval_id=exc.approval_id,
                tool=exc.tool_name,
                **pending_info(approval),
            )
        return ApprovalPending(
            run_id=exc.run_id, approval_id=exc.approval_id, tool=exc.tool_name
        )
    except AppError:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("agent run failed")
        raise AppError(ErrorCode.INTERNAL_ERROR, "Agent 执行失败", status_code=500) from exc
    finally:
        run_id_var.reset(token)

    return SendMessageResponse(
        run_id=run_id,
        user_message=user_message,
        assistant_message=assistant_message,
    )


@router.post(
    "/conversations/{conversation_id}/messages/stream",
    responses={
        **_MODEL_ERRORS,
        200: {
            "description": "SSE 事件流：run.started / delta / tool.call / tool.result / completed / error",
            "content": {"text/event-stream": {}},
        },
    },
)
async def stream_message(
    conversation_id: str,
    payload: MessageCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """以 SSE 流式返回本次运行。

    鉴权、配额、会话存在性在**建立流之前**校验，这样失败仍然是正常的 HTTP 错误码；
    一旦开始推送，就只能用 `error` 事件告知客户端。

    运行本身跑在独立任务里：客户端断开只退订，运行会继续跑完并落库，
    之后可以用 `/runs/{id}/events/stream` 回放结果。
    """
    conversation = get_or_404(db, Conversation, conversation_id, "Conversation")
    enforce_run_quota(db, principal.key_id)
    prepared = await prepare_message_content(payload, db=db, conversation_id=conversation.id)
    if prepared.image_urls:
        require_vision_model(get_or_404(db, Agent, conversation.agent_id, "Agent").model)

    run_id = f"run_{uuid4().hex}"
    request_id = request_id_var.get()
    hub = get_run_hub()
    channel = hub.create(run_id)

    async def run_and_publish() -> None:
        run_token = run_id_var.set(run_id)
        principal_token = principal_key_id_var.set(principal.key_id)
        session = SessionLocal()
        try:
            conversation = session.get(Conversation, conversation_id)
            if conversation is None:
                channel.publish(
                    {"type": "error", "code": ErrorCode.NOT_FOUND, "message": "Conversation not found"}
                )
                return

            async for event in AgentRuntime().respond_stream(
                session, conversation, prepared.content, mode=payload.mode, image_urls=prepared.image_urls
            ):
                if event.get("type") == "completed":
                    _persist_completed_event(session, run_id, event)
                channel.publish(event)
                # 增量文本不落库；其余事件逐条提交，重连方才能看到进展
                if event.get("type") != "delta":
                    session.commit()
        except AppError as exc:
            # 业务错误（如 guardrail_blocked）保留稳定错误码；不要把 400 说成 500。
            session.rollback()
            channel.publish({"type": "error", "code": exc.code, "message": exc.message})
        except Exception:
            logger.exception("stream run failed", extra={"fields": {"run_id": run_id}})
            session.rollback()
            channel.publish(
                {"type": "error", "code": ErrorCode.INTERNAL_ERROR, "message": "服务器内部错误"}
            )
        finally:
            session.close()
            channel.close()
            hub.discard(run_id)
            principal_key_id_var.reset(principal_token)
            run_id_var.reset(run_token)

    # 必须先订阅再启动任务：Mock provider 可能在 StreamingResponse 开始迭代前
    # 就跑完，届时事件会被发进「还不存在的订阅者」而丢失。队列本身是缓冲。
    queue = channel.subscribe()
    channel.task = asyncio.create_task(run_and_publish())

    async def event_stream():
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield sse_event(event)
        finally:
            # 客户端断开只会退订，不会取消运行任务
            channel.unsubscribe(queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # 关掉 nginx 等反向代理的响应缓冲，否则会攒够一批才吐给客户端。
            "X-Accel-Buffering": "no",
            "X-Request-ID": request_id,
        },
    )


def _persist_completed_event(session: Session, run_id: str, event: dict) -> None:
    """把「完成」事件落库，重连方靠它拿到最终消息。"""
    # 必须先 flush：session 是 autoflush=False 的，否则 max(seq) 看不到
    # 本次运行刚追加、还没写盘的事件，新事件会复用同一个 seq。
    session.flush()
    next_seq = (
        session.scalar(select(func.max(RunEvent.seq)).where(RunEvent.run_id == run_id)) or 0
    ) + 1
    session.add(RunEvent(run_id=run_id, seq=next_seq, type="completed", payload=event))
