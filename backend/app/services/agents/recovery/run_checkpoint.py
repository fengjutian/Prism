import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.logging import log_event
from app.models.entities import (
    Agent,
    AgentRelease,
    Conversation,
    Message,
    Run,
    RunEvent,
)
from app.services.agents.catalog import agent_releases
from app.services.agents.runtime.run_state import RunState
from app.services.agents.tools.run_tool_execution import resume_code_mode_tool
from app.services.agents.tools.run_tools import (
    amoderated_tool_result_message,
    apply_tool_search,
    available_tool_specs,
    conversation_has_offloaded,
    read_only_tool_names,
    with_code_mode,
)
from app.services.agents.tools.tool_loading import CHECKPOINT_TOOLS, checkpoint_tools
from app.services.conversations.context import (
    ContextResult,
)
from app.services.conversations.conversation_modes import filter_tool_specs, normalize_mode
from app.services.execution.code_mode import CODE_MODE_TOOL_NAME
from app.services.execution.runs import (
    STATUS_RUNNING,
    STATUS_WAITING_APPROVAL,
    RunRecorder,
)
from app.services.governance import sensitivity
from app.services.governance.approvals import ApprovalRequired
from app.services.model_providers.model_gateway import (
    ToolCall,
)
from app.services.tooling.core.gateway import (
    ToolCallOutcome,
)
from app.services.tooling.core.offload import (
    with_artifact_tools,
)
from app.services.usage_reporting.quota import estimate_tokens

logger = logging.getLogger(__name__)
_ORIGINAL_MESSAGE_KEY = "_checkpoint_user_message_id"


def checkpoint_user_message(db: Session, run: Run) -> Message:
    """Locate the originating input without including messages added after the run started."""
    checkpoint = run.checkpoint or []
    original_id = checkpoint[0].get(_ORIGINAL_MESSAGE_KEY) if checkpoint else None
    query = select(Message).where(Message.conversation_id == run.conversation_id, Message.role == "user")
    if original_id is not None:
        message = db.scalar(query.where(Message.id == original_id))
        if message is not None:
            return message
    else:
        # The first run.started event is written after the user input and before
        # model I/O. Fall back to the first pause for older event streams.
        for event_type in ("run.started", "run.waiting_approval"):
            bound = db.scalar(
                select(RunEvent.created_at)
                .where(RunEvent.run_id == run.id, RunEvent.type == event_type)
                .order_by(RunEvent.seq)
                .limit(1)
            )
            if bound is not None:
                break
        if bound is not None and run.started_at is not None:
            candidates = db.scalars(
                query.where(Message.created_at >= run.started_at, Message.created_at <= bound).limit(2)
            ).all()
            if len(candidates) == 1:
                return candidates[0]
            if candidates:
                raise AppError(ErrorCode.CONFLICT, "无法恢复旧审批：存在多条可能的原始用户消息", status_code=409)

    raise AppError(ErrorCode.CONFLICT, "无法恢复运行：无法定位原始用户消息", status_code=409)


def pause_for_approval(db: Session, state: RunState, exc: ApprovalRequired) -> None:
    """保存现场：检查点进数据库，进程重启后审批依然有效。"""
    state.run.status = STATUS_WAITING_APPROVAL
    checkpoint = [
        {key: value for key, value in message.items() if key != "image_urls"} for message in state.messages
    ]
    # Keep the list format for existing readers. Strip this metadata before model I/O.
    checkpoint[0][_ORIGINAL_MESSAGE_KEY] = state.user_message.id
    checkpoint_tools(checkpoint[0], state)
    state.run.checkpoint = checkpoint
    state.run.checkpoint_iteration = exc.iteration
    state.run.finished_at = None
    # 暂停前已经跑过的模型调用也是真实计量：先记在 Run 行上，
    # 续跑时接着往上加（否则续跑后的合计会少算前面几轮）。
    state.run.prompt_tokens = state.prompt_tokens if state.tokens_complete else None
    state.run.completion_tokens = state.completion_tokens if state.tokens_complete else None
    state.recorder.event(
        "run.waiting_approval",
        approval_id=exc.approval_id,
        tool=exc.tool_name,
        iteration=exc.iteration,
    )
    db.commit()
    log_event(
        logger,
        "agent run paused for approval",
        run_id=state.run_id,
        tool=exc.tool_name,
        approval_id=exc.approval_id,
    )


def restore_run(db: Session, run: Run) -> RunState:
    """从检查点还原运行状态。"""
    agent = db.get(Agent, run.agent_id) if run.agent_id else None
    conversation = db.get(Conversation, run.conversation_id) if run.conversation_id else None
    if agent is None or conversation is None:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "无法恢复运行：Agent 或会话已不存在",
            status_code=409,
        )

    previous = []
    messages = list(run.checkpoint or [])
    if messages:
        messages[0] = dict(messages[0])
        messages[0].pop(_ORIGINAL_MESSAGE_KEY, None)
        previous = messages[0].pop(CHECKPOINT_TOOLS, [])
    mode = normalize_mode(conversation.mode)
    tool_specs = filter_tool_specs(
        available_tool_specs(db, agent=agent, run=run),
        mode=mode,
        read_only_names=read_only_tool_names(db, agent_id=agent.id),
    )
    # 续跑时同样要把 artifact.read / artifact.list 补回来：检查点里可能有被旁路的结果
    if conversation_has_offloaded(db, conversation_id=conversation.id):
        tool_specs = with_artifact_tools(tool_specs)
    user_message = checkpoint_user_message(db, run)

    # 续跑必须沿用**当初那条发布**：按当前流量重新分流会让一次审批后的运行
    # 悄悄换到另一版，检查点里的上下文与模型就对不上了。
    release = db.get(AgentRelease, run.release_id) if run.release_id else None
    effective = agent_releases.effective_agent(agent, release)
    if run.model and run.model != effective.model:
        effective = replace(effective, model=run.model)

    tool_specs, tool_names, deferred_specs = apply_tool_search(
        specs=tool_specs,
        bound_names=set(agent.tool_names or []),
        query=user_message.content or "",
        restored=previous,
    )
    tool_specs = with_code_mode(tool_specs)
    tool_names = [spec["function"]["name"] for spec in tool_specs]

    recorder = RunRecorder(db, run)
    if previous or deferred_specs:
        recorder.event(
            "tools.window",
            offered=len(tool_names),
            deferred=len(deferred_specs),
            resumed=True,
            restored=[n for n in previous if n in tool_names] if isinstance(previous, list) else [],
        )
    return RunState(
        agent=effective,
        run=run,
        recorder=recorder,
        user_message=user_message,
        # SQLite 读回来是 naive，补成 UTC 再做时间比较
        user_created_at=(
            user_message.created_at
            if user_message.created_at.tzinfo
            else user_message.created_at.replace(tzinfo=UTC)
        ),
        run_id=run.id,
        fallback={},
        context=ContextResult(
            messages=[],
            used_chars=sum(len(str(m.get("content") or "")) for m in messages),
            dropped_messages=0,
            truncated_newest=False,
        ),
        tool_specs=tool_specs,
        tool_names=tool_names,
        deferred_specs=deferred_specs,
        messages=messages,
        start_iteration=(run.checkpoint_iteration or 0) + 1,
        # 续跑要接着之前那几轮的 token 累计——暂停前已经记在 Run 行上了。
        prompt_tokens=run.prompt_tokens,
        completion_tokens=run.completion_tokens,
        tokens_complete=run.prompt_tokens is not None,
        # 预估消耗也接着来：挂起前那几轮已经烧掉的额度不该被忘掉，
        # 否则运行预算会在续跑时被"重置"一次。
        estimated_tokens=estimate_tokens(messages),
    )


async def prepare_approval_resume(
    db: Session,
    run: Run,
    *,
    decision: str,
    outcome: ToolCallOutcome | None,
    approved_call_id: str | None,
    reason: str | None,
    run_tool: Callable[[Session, RunState, ToolCall, int], Awaitable[tuple[ToolCallOutcome, str | None]]],
) -> RunState:
    """Restore the checkpoint and supply a result for every pending tool call."""
    state = restore_run(db, run)
    # 续跑发生在一个新的请求/任务里：上下文变量不会跟着审批请求带过来。
    # 不在这里恢复，一次 L3 运行在审批通过后就会被当成 L1 放行出去。
    conversation = db.get(Conversation, run.conversation_id) if run.conversation_id else None
    if conversation is not None:
        sensitivity.set_run_level(conversation.sensitivity)
    # A batch can pause again after some results have already been appended.
    # Keep those results and only process IDs that have no tool message yet.
    completed_ids = set()
    pending = {}
    for message in reversed(state.messages):
        if message.get("role") != "tool":
            pending = message
            break
        completed_ids.add(message.get("tool_call_id"))
    calls = [
        ToolCall(
            id=item["id"],
            name=item["function"]["name"],
            arguments=json.loads(item["function"]["arguments"] or "{}"),
        )
        for item in pending.get("tool_calls", [])
        if item["id"] not in completed_ids
    ]
    if not calls:
        raise AppError(ErrorCode.INTERNAL_ERROR, "检查点里没有待处理工具调用", status_code=409)

    for call in calls:
        offloaded = None
        code_state = run.code_mode_state
        if call.name == CODE_MODE_TOOL_NAME and isinstance(code_state, dict):
            expected_call_id = str(code_state.get("call_id") or "")
            if decision == "approved" and approved_call_id != expected_call_id:
                raise AppError(
                    ErrorCode.CONFLICT,
                    "审批与 Code Mode 快照不匹配，无法续跑",
                    status_code=409,
                )
            try:
                resolved, offloaded = await resume_code_mode_tool(
                    db,
                    state,
                    call=call,
                    iteration=state.start_iteration - 1,
                    code_state=code_state,
                    outcome=outcome if decision == "approved" else None,
                    rejection_message=(reason or "用户拒绝了该工具调用") if decision == "rejected" else None,
                )
            except ApprovalRequired as exc:
                pause_for_approval(db, state, exc)
                raise
            run.code_mode_state = None
            state.messages.append(await amoderated_tool_result_message(db, call, resolved, offloaded))
            continue
        if outcome is not None and call.id == approved_call_id:
            resolved = outcome
        elif decision == "rejected":
            resolved = ToolCallOutcome(
                invocation_id="",
                tool_name=call.name,
                status="rejected",
                allowed=False,
                reason="用户拒绝",
                error_code="tool_rejected",
                error_message=reason or "用户拒绝了该工具调用，请勿重试，直接给出你能给的最佳回答。",
            )
        else:
            try:
                resolved, offloaded = await run_tool(db, state, call, state.start_iteration - 1)
            except ApprovalRequired as exc:
                pause_for_approval(db, state, exc)
                raise
        state.messages.append(await amoderated_tool_result_message(db, call, resolved, offloaded))

    run.status = STATUS_RUNNING
    db.flush()

    return state
