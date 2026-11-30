import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.logging import log_event
from app.core.request_context import principal_key_id_var, run_id_var
from app.core.telemetry import record_run, span
from app.core.tenancy import current_tenant
from app.models.entities import (
    Agent,
    Conversation,
    Message,
    Run,
    ToolApproval,
    ToolInvocation,
    now_utc,
)
from app.schemas.dto import MessageRead
from app.services.approvals import STATUS_PENDING_APPROVAL, ApprovalRequired
from app.services.attachments import link_attachments
from app.services.context import (
    _PER_MESSAGE_OVERHEAD,
    ChatMessage,
    ContextBreakdown,
    ContextResult,
    build_breakdown,
    build_messages,
    measure_tool_specs,
    trim_to_budget,
)
from app.services.conversation_modes import filter_tool_specs, mode_hint, normalize_mode
from app.services.memory import retrieve_block
from app.services.model_gateway import (
    ModelProvider,
    ModelReply,
    StreamDone,
    TextDelta,
    ToolCall,
    get_model_provider,
)
from app.services.policy import PolicyEngine
from app.services.runs import (
    STATUS_RUNNING,
    STATUS_WAITING_APPROVAL,
    RunRecorder,
    finalize_failure,
)
from app.services.skills import compose_system_prompt
from app.services.summarizer import summarize_history
from app.services.tool_gateway import ToolCallOutcome, ToolGateway
from app.services.tool_offload import (
    ARTIFACT_READ_TOOL_NAME,
    artifact_read_spec,
    build_envelope,
    offload_span,
    serialize_result,
    should_offload,
)
from app.services.tool_registry import ToolRegistry

logger = logging.getLogger(__name__)

# 单次工具调用最多往运行事件里记多少行执行日志。
# 实时流不限（那是给人看的），但落库的行数要有上限——一个话痨工具打印几千行，
# 不该把运行事件表灌满。
MAX_TOOL_LOG_EVENTS = 50


def max_iterations_message(limit: int) -> str:
    return (
        "（已达到单次运行的工具调用轮次上限，未能给出最终回答。"
        f"上限为 {limit} 轮，请缩小任务范围后重试。）"
    )


@dataclass
class _RunState:
    """一次运行的共享状态：流式与非流式走同一套准备与收尾。"""

    agent: Agent
    run: Run
    recorder: RunRecorder
    user_message: Message
    user_created_at: datetime
    run_id: str
    fallback: dict[str, Any]
    context: ContextResult
    tool_specs: list[dict[str, Any]]
    tool_names: list[str]
    messages: list[dict[str, Any]]
    # 从检查点续跑时的起始轮次（新运行为 1）
    start_iteration: int = 1
    # system 部分的构成（各来源的字符数），用于上下文占用分解
    context_parts: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class _LoopUsage:
    """一次运行里所有模型调用的 token 合计。

    工具循环里模型可能被调用多次，每次都是一次真实计量，要**累加**——
    只取最后一次会把中间的消耗抹掉。

    `reported_calls` 是上报了 usage 的调用次数，`calls` 是总调用次数。
    两者不等说明这次汇总是下界（部分迭代没上报）。
    """

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reported_calls: int = 0
    calls: int = 0


class AgentRuntime:
    """Agent Loop 的唯一编排点：拼上下文 → 调模型 → 治理工具 → 落库。

    provider 可注入，便于测试替换；默认按配置读取。
    """

    def __init__(self, provider: ModelProvider | None = None) -> None:
        self._provider = provider

    # ------------------------------------------------------------------
    # 非流式
    # ------------------------------------------------------------------

    async def respond(
        self,
        db: Session,
        conversation: Conversation,
        user_content: str,
        *,
        mode: str | None = None,
        attachment_ids: list[str] | None = None,
    ) -> tuple[Message, Message]:
        """非流式入口：在外面套一层 span 与指标，主体逻辑在 _respond。"""
        started = time.perf_counter()
        outcome = "failed"
        with span("agent.run") as current:
            current.set_attribute("tenant.id", current_tenant())
            try:
                result = await self._respond(
                    db,
                    conversation,
                    user_content,
                    current,
                    mode=mode,
                    attachment_ids=attachment_ids,
                )
                outcome = "succeeded"
                return result
            finally:
                current.set_attribute("run.status", outcome)
                record_run(
                    status=outcome, duration_ms=(time.perf_counter() - started) * 1000
                )

    async def _respond(
        self,
        db: Session,
        conversation: Conversation,
        user_content: str,
        current,
        *,
        mode: str | None = None,
        attachment_ids: list[str] | None = None,
    ) -> tuple[Message, Message]:
        state = await self._start(
            db, conversation, user_content, mode=mode, attachment_ids=attachment_ids
        )
        current.set_attribute("agent.id", state.agent.id)
        current.set_attribute("run.id", state.run_id)
        current.set_attribute("model", state.agent.model)
        try:
            answer, iterations, tool_call_count, usage = await self._run_loop(db, state)
        except ApprovalRequired as exc:
            self._pause_for_approval(db, state, exc)
            raise
        except AppError as exc:
            self._fail(db, state, exc.code, exc.message)
            raise
        except Exception as exc:
            logger.exception("agent run crashed", extra={"fields": {"run_id": state.run_id}})
            self._fail(db, state, ErrorCode.INTERNAL_ERROR, type(exc).__name__)
            raise

        return self._finish(
            db,
            state,
            answer=answer,
            iterations=iterations,
            tool_calls=tool_call_count,
            usage=usage,
        )

    # ------------------------------------------------------------------
    # 流式
    # ------------------------------------------------------------------

    async def respond_stream(
        self,
        db: Session,
        conversation: Conversation,
        user_content: str,
        *,
        mode: str | None = None,
        attachment_ids: list[str] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """流式入口：套一层 span 与指标，主体逻辑在 _respond_stream。"""
        started = time.perf_counter()
        outcome = "failed"
        with span("agent.run", **{"agent.stream": True}) as current:
            current.set_attribute("tenant.id", current_tenant())
            try:
                async for event in self._respond_stream(
                    db,
                    conversation,
                    user_content,
                    current,
                    mode=mode,
                    attachment_ids=attachment_ids,
                ):
                    if event.get("type") == "completed":
                        outcome = "succeeded"
                    yield event
            finally:
                current.set_attribute("run.status", outcome)
                record_run(
                    status=outcome, duration_ms=(time.perf_counter() - started) * 1000
                )

    async def _respond_stream(
        self,
        db: Session,
        conversation: Conversation,
        user_content: str,
        current,
        *,
        mode: str | None = None,
        attachment_ids: list[str] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """逐事件产出，最后落库。

        事件：run.started / delta / tool.call / tool.result / completed / error。
        与非流式共用 _start/_finish，保证两条路径的行为不会分叉。
        """
        state = await self._start(
            db, conversation, user_content, mode=mode, attachment_ids=attachment_ids
        )
        current.set_attribute("agent.id", state.agent.id)
        current.set_attribute("run.id", state.run_id)
        current.set_attribute("model", state.agent.model)
        try:
            yield {"type": "run.started", "run_id": state.run_id}

            provider = self._provider or get_model_provider()
            answer = ""
            iterations = 0
            tool_call_count = 0
            # token 累加器：流式路径有自己的一套循环（要边产事件边问模型），
            # 所以这里和 _run_loop 各记各的——但口径必须一致：多次调用要累加。
            prompt_total = 0
            completion_total = 0
            reported_calls = 0
            total_calls = 0

            for iteration in range(1, max(1, settings.max_tool_iterations) + 1):
                iterations = iteration
                # 请求前先把上下文裁回预算内，再量占用——裁完才是真正发出去的
                breakdown = self._trim_context(state)
                state.recorder.event(
                    "model.request",
                    iteration=iteration,
                    message_count=len(state.messages),
                    tools=state.tool_names,
                    streaming=True,
                    context=breakdown.to_dict(),
                )

                streamed: list[str] = []
                reply = ModelReply()
                with span(
                    "model.request",
                    iteration=iteration,
                    model=state.agent.model,
                    streaming=True,
                ) as model_span:
                    model_span.set_attribute("context.used_chars", breakdown.used_chars)
                    model_span.set_attribute("context.over_budget", breakdown.over_budget)
                    model_span.set_attribute(
                        "context.tool_result_chars", breakdown.tool_result_chars
                    )
                    model_span.set_attribute("context.tool_spec_chars", breakdown.tool_spec_chars)
                    async for event in provider.stream(
                        model=state.agent.model,
                        messages=state.messages,
                        tools=state.tool_specs or None,
                    ):
                        if isinstance(event, TextDelta):
                            streamed.append(event.text)
                            yield {"type": "delta", "text": event.text}
                        elif isinstance(event, StreamDone):
                            reply = event.reply
                    model_span.set_attribute("reply.tool_calls", len(reply.tool_calls))
                    if reply.prompt_tokens is not None:
                        model_span.set_attribute("reply.prompt_tokens", reply.prompt_tokens)
                    if reply.completion_tokens is not None:
                        model_span.set_attribute(
                            "reply.completion_tokens", reply.completion_tokens
                        )
                total_calls += 1
                if reply.prompt_tokens is not None or reply.completion_tokens is not None:
                    reported_calls += 1
                    prompt_total += int(reply.prompt_tokens or 0)
                    completion_total += int(reply.completion_tokens or 0)

                state.recorder.event(
                    "model.response",
                    iteration=iteration,
                    text_chars=len(reply.text),
                    tool_calls=[call.name for call in reply.tool_calls],
                )

                if not reply.tool_calls:
                    answer = reply.text or "".join(streamed)
                    break

                state.messages.append(self._assistant_tool_call_message(reply))
                for call in reply.tool_calls:
                    tool_call_count += 1
                    yield {"type": "tool.call", "tool": call.name, "arguments": call.arguments}
                    # 工具调用是个 await 里的黑盒：等它跑完，中间发生了什么外面看不到。
                    # 所以让日志行进队列，生成器在「工具结束」和「有新日志」之间
                    # 来回等，谁先来先处理谁——这样执行过程能实时出现在 SSE 里。
                    log_queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
                    tool_task = asyncio.create_task(
                        self._run_tool(
                            db,
                            state,
                            call,
                            iteration,
                            # 日志回调是 (stream, text) 两个参数，队列只收一个：
                            # 这里包一层，别让签名不匹配把日志泵打死。
                            # queue 用默认参数绑死：外层是循环，别让闭包抓到
                            # 下一轮的队列。
                            on_log=lambda stream, text, queue=log_queue: queue.put_nowait(
                                (stream, text)
                            ),
                        )
                    )
                    log_task = asyncio.create_task(log_queue.get())
                    try:
                        while True:
                            done, _ = await asyncio.wait(
                                {tool_task, log_task}, return_when=asyncio.FIRST_COMPLETED
                            )
                            if log_task in done:
                                stream, text = log_task.result()
                                yield {
                                    "type": "tool.log",
                                    "tool": call.name,
                                    "stream": stream,
                                    "text": text,
                                }
                                log_task = asyncio.create_task(log_queue.get())
                                continue
                            outcome, offloaded = tool_task.result()
                            break
                        # 工具结束了，队列里可能还压着几行日志，补吐出来
                        while not log_queue.empty():
                            stream, text = log_queue.get_nowait()
                            yield {
                                "type": "tool.log",
                                "tool": call.name,
                                "stream": stream,
                                "text": text,
                            }
                    finally:
                        log_task.cancel()
                    yield {
                        "type": "tool.result",
                        "tool": call.name,
                        "status": outcome.status,
                        "error_code": outcome.error_code,
                        # SSE 保持全量：帧不占上下文预算，调试时也能看到原始结果。
                        # 旁路只影响「给模型看什么」。
                        "result": outcome.result,
                    }
                    state.messages.append(self._tool_result_message(call, outcome, offloaded))
            else:
                log_event(
                    logger,
                    "tool loop hit max iterations",
                    level=logging.WARNING,
                    max_iterations=settings.max_tool_iterations,
                )
                answer = max_iterations_message(max(1, settings.max_tool_iterations))

            user_message, assistant_message = self._finish(
                db,
                state,
                answer=answer,
                iterations=iterations,
                tool_calls=tool_call_count,
                usage=_LoopUsage(
                    prompt_tokens=prompt_total if reported_calls else None,
                    completion_tokens=completion_total if reported_calls else None,
                    reported_calls=reported_calls,
                    calls=total_calls,
                ),
            )
            yield {
                "type": "completed",
                "run_id": state.run_id,
                "user_message": MessageRead.model_validate(user_message).model_dump(mode="json"),
                "assistant_message": MessageRead.model_validate(assistant_message).model_dump(mode="json"),
            }
        except AppError as exc:
            self._fail(db, state, exc.code, exc.message)
            yield {"type": "error", "code": exc.code, "message": exc.message}
        except ApprovalRequired as exc:
            # 暂停而不是失败：保存检查点，把审批 id 告诉客户端，流到此结束
            self._pause_for_approval(db, state, exc)
            yield {
                "type": "run.waiting_approval",
                "run_id": state.run_id,
                "approval_id": exc.approval_id,
                "tool": exc.tool_name,
            }
        except GeneratorExit:
            # 客户端中途断开：把运行标记出来，避免永远停留在 running。
            self._fail(db, state, "client_disconnected", "客户端在流式中断开了连接")
            raise
        except Exception:
            logger.exception("agent stream crashed", extra={"fields": {"run_id": state.run_id}})
            self._fail(db, state, ErrorCode.INTERNAL_ERROR, "服务器内部错误")
            yield {"type": "error", "code": ErrorCode.INTERNAL_ERROR, "message": "服务器内部错误"}

    # ------------------------------------------------------------------
    # 共享的准备与收尾
    # ------------------------------------------------------------------

    async def _start(
        self,
        db: Session,
        conversation: Conversation,
        user_content: str,
        *,
        mode: str | None = None,
        attachment_ids: list[str] | None = None,
    ) -> _RunState:
        agent = db.get(Agent, conversation.agent_id)
        if agent is None:
            raise AppError(ErrorCode.NOT_FOUND, "Agent not found", status_code=404)

        run_id = run_id_var.get() or f"run_{uuid4().hex}"
        key_id = principal_key_id_var.get()
        fallback = {
            "agent_id": agent.id,
            "conversation_id": conversation.id,
            "key_id": key_id,
            "model": agent.model,
        }

        run = Run(id=run_id, status=STATUS_RUNNING, started_at=now_utc(), **fallback)
        db.add(run)
        db.flush()

        recorder = RunRecorder(db, run)
        # 单次请求可临时覆盖；否则用会话上的粘性设置；再否则回落默认值。
        resolved_mode = normalize_mode(mode or conversation.mode, default=settings.default_conversation_mode)

        base_prompt = agent.system_prompt or ""
        system_prompt, applied_skills = compose_system_prompt(db, agent)
        # 技能块拼在 base 之后。差值里含 "\n\n" 与块间 "\n" 的分隔符，
        # 扣掉它们，剩下的才是技能自己占的份。
        separator_chars = 2 + max(0, len(applied_skills) - 1) if applied_skills else 0
        skills_chars = max(0, len(system_prompt) - len(base_prompt) - separator_chars)
        hint = mode_hint(resolved_mode)
        hint_chars = len(hint) if hint else 0
        if hint:
            system_prompt = f"{system_prompt}\n\n{hint}".strip()

        # 长期记忆：只注入与本次输入相关的条目；没有记忆时这里是空操作
        memory_chars = 0
        if settings.memory_enabled:
            memory_block = retrieve_block(
                db,
                user_content,
                agent_id=agent.id,
                limit=settings.memory_inject_limit,
            )
            if memory_block:
                memory_chars = len(memory_block)
                system_prompt = f"{system_prompt}\n\n{memory_block}".strip()
                log_event(
                    logger,
                    "memory injected",
                    conversation_id=conversation.id,
                    memory_chars=len(memory_block),
                )

        context_parts = {
            "agent": len(base_prompt),
            "skills": skills_chars,
            "mode": hint_chars,
            "memory": memory_chars,
        }
        user_created_at = now_utc()
        user_message = Message(
            conversation_id=conversation.id,
            role="user",
            content=user_content,
            created_at=user_created_at,
        )
        db.add(user_message)
        db.flush()

        # 附件挂到这条消息上。放在这里而不是路由层，是因为路由层拿不到
        # 「运行时刚建出来的这条 user 消息」的 id——流式路径下运行跑在另一个
        # 会话里，事后反查容易和并发运行串台。两条路径（流式/非流式）共用
        # _start，所以这里挂一次，两边都生效。
        if attachment_ids:
            linked = link_attachments(
                db,
                message_id=user_message.id,
                conversation_id=conversation.id,
                attachment_ids=attachment_ids,
            )
            if linked:
                log_event(
                    logger,
                    "attachments linked",
                    conversation_id=conversation.id,
                    message_id=user_message.id,
                    count=linked,
                )

        history_rows = db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at.asc())
        ).all()
        history = [
            ChatMessage(role=m.role, content=m.content)
            for m in history_rows
            if m.role in {"user", "assistant"}
        ]

        summary = await self._ensure_summary(db, conversation, agent, history, system_prompt)
        context_parts["summary"] = len(summary) if summary else 0
        context = build_messages(
            system_prompt, history, settings.context_max_chars, summary=summary
        )

        # 只把「策略已放行」的工具暴露给模型：模型连看不到的工具都不会去请求。
        # ask / plan 模式再收窄到只读工具，被裁掉的工具对模型而言不存在。
        all_specs = self._available_tool_specs(db, agent_id=agent.id)
        tool_specs = filter_tool_specs(
            all_specs,
            mode=resolved_mode,
            read_only_names=self._read_only_tool_names(db, agent_id=agent.id),
        )
        tool_names = [spec["function"]["name"] for spec in tool_specs]
        # 之前有旁路结果时，把 artifact.read 一起暴露给模型，
        # 这样它能在新一轮对话里把细节读回来。
        if self._conversation_has_offloaded(db, conversation_id=conversation.id):
            tool_specs = [*tool_specs, artifact_read_spec()]
            tool_names = [*tool_names, ARTIFACT_READ_TOOL_NAME]
        messages: list[dict[str, Any]] = [
            {"role": m.role, "content": m.content} for m in context.messages
        ]

        state = _RunState(
            agent=agent,
            run=run,
            recorder=recorder,
            user_message=user_message,
            user_created_at=user_created_at,
            run_id=run_id,
            fallback=fallback,
            context=context,
            tool_specs=tool_specs,
            tool_names=tool_names,
            messages=messages,
            context_parts=context_parts,
        )

        # run.started 放在上下文建好之后记录，这样它能带上占用分解；
        # 相对顺序不变（它仍然排在 context.trimmed 与 model.request 之前）。
        recorder.event(
            "run.started",
            agent_id=agent.id,
            conversation_id=conversation.id,
            model=agent.model,
            skills=applied_skills,
            mode=resolved_mode,
            context=self._context_breakdown(state).to_dict(),
        )
        if context.dropped_messages or context.truncated_newest:
            log_event(
                logger,
                "context trimmed to budget",
                conversation_id=conversation.id,
                history_messages=len(history),
                kept_messages=len(context.messages) - 1,
                dropped_messages=context.dropped_messages,
                truncated_newest=context.truncated_newest,
                used_chars=context.used_chars,
                max_chars=settings.context_max_chars,
            )
            recorder.event(
                "context.trimmed",
                stage="history_load",
                history_messages=len(history),
                dropped_messages=context.dropped_messages,
                truncated_newest=context.truncated_newest,
                used_chars=context.used_chars,
                max_chars=settings.context_max_chars,
            )

        log_event(
            logger,
            "agent run started",
            agent_id=agent.id,
            conversation_id=conversation.id,
            model=agent.model,
            mode=resolved_mode,
            context_messages=len(context.messages),
            available_tools=tool_names,
            hidden_tools=len(all_specs) - len(tool_specs),
        )

        return state

    def _context_breakdown(self, state: _RunState) -> ContextBreakdown:
        """算当前这一次请求的上下文占用分解。

        量的是**即将发给模型的消息**（`state.messages`），不是历史装载结果：
        工具循环会往里追加 assistant 工具调用消息和工具结果消息，
        这些东西从来不受 `CONTEXT_MAX_CHARS` 约束——不量出来就看不见。
        """
        return build_breakdown(
            budget_chars=settings.context_max_chars,
            messages=state.messages,
            parts=state.context_parts,
            tool_spec_chars=measure_tool_specs(state.tool_specs),
            dropped_messages=state.context.dropped_messages,
            truncated_newest=state.context.truncated_newest,
        )

    def _trim_context(self, state: _RunState) -> ContextBreakdown:
        """请求前把上下文裁回预算内，返回裁完后的占用分解。

        预算只管初始装载，工具循环里累积的工具结果从不受它约束——
        这里补上那道闸：超了就裁，裁完再发。

        裁剪是不可逆的，所以只在真的超预算时才动刀（`trim_to_budget` 内部
        会先判断）。裁剪的合法性由 `trim_to_budget` 保证：
        assistant 的工具调用消息与它的 tool 结果成对处理，不会拆散。
        """
        if settings.context_tool_loop_trim_enabled:
            outcome = trim_to_budget(state.messages, budget_chars=settings.context_max_chars)
            if outcome.changed:
                # 就地替换：检查点（state.run.checkpoint）引用的是同一个列表，
                # 续跑时拿到的就是裁剪后的合法序列。
                state.messages[:] = outcome.messages
                state.recorder.event(
                    "context.trimmed",
                    stage="tool_loop",
                    dropped_tool_groups=outcome.dropped_tool_groups,
                    truncated_tool_results=outcome.truncated_tool_results,
                    dropped_history_messages=outcome.dropped_history_messages,
                    saved_chars=outcome.saved_chars,
                    used_chars=outcome.used_chars,
                    max_chars=settings.context_max_chars,
                    still_over_budget=outcome.still_over_budget,
                )
                if outcome.still_over_budget:
                    log_event(
                        logger,
                        "context still over budget after trimming",
                        level=logging.WARNING,
                        run_id=state.run_id,
                        used_chars=outcome.used_chars,
                        max_chars=settings.context_max_chars,
                    )
        return self._context_breakdown(state)

    async def _run_loop(self, db: Session, state: _RunState) -> tuple[str, int, int, _LoopUsage]:
        """模型 ⇄ 工具循环。需要审批时抛 ApprovalRequired，由调用方保存现场。"""
        provider = self._provider or get_model_provider()
        answer = ""
        iterations = state.start_iteration
        tool_call_count = 0
        # token 累加器：一次运行里模型可能被调用多次，每次都要计量。
        prompt_total = 0
        completion_total = 0
        reported_calls = 0
        total_calls = 0

        for offset in range(max(1, settings.max_tool_iterations)):
            iteration = state.start_iteration + offset
            iterations = iteration
            # 请求前先把上下文裁回预算内，再量占用——裁完才是真正发出去的
            breakdown = self._trim_context(state)
            state.recorder.event(
                "model.request",
                iteration=iteration,
                message_count=len(state.messages),
                tools=state.tool_names,
                context=breakdown.to_dict(),
            )
            with span("model.request", iteration=iteration, model=state.agent.model) as model_span:
                model_span.set_attribute("context.used_chars", breakdown.used_chars)
                model_span.set_attribute("context.over_budget", breakdown.over_budget)
                model_span.set_attribute("context.tool_result_chars", breakdown.tool_result_chars)
                model_span.set_attribute("context.tool_spec_chars", breakdown.tool_spec_chars)
                reply = await provider.generate(
                    model=state.agent.model,
                    messages=state.messages,
                    tools=state.tool_specs or None,
                )
                model_span.set_attribute("reply.text_chars", len(reply.text))
                model_span.set_attribute("reply.tool_calls", len(reply.tool_calls))
                if reply.prompt_tokens is not None:
                    model_span.set_attribute("reply.prompt_tokens", reply.prompt_tokens)
                if reply.completion_tokens is not None:
                    model_span.set_attribute("reply.completion_tokens", reply.completion_tokens)
            total_calls += 1
            if reply.prompt_tokens is not None or reply.completion_tokens is not None:
                reported_calls += 1
                prompt_total += int(reply.prompt_tokens or 0)
                completion_total += int(reply.completion_tokens or 0)
            state.recorder.event(
                "model.response",
                iteration=iteration,
                text_chars=len(reply.text),
                tool_calls=[call.name for call in reply.tool_calls],
            )

            if not reply.tool_calls:
                answer = reply.text
                break

            state.messages.append(self._assistant_tool_call_message(reply))
            for call in reply.tool_calls:
                tool_call_count += 1
                outcome, offloaded = await self._run_tool(db, state, call, iteration)
                state.messages.append(self._tool_result_message(call, outcome, offloaded))
        else:
            log_event(
                logger,
                "tool loop hit max iterations",
                level=logging.WARNING,
                max_iterations=settings.max_tool_iterations,
            )
            answer = max_iterations_message(max(1, settings.max_tool_iterations))

        return answer, iterations, tool_call_count, _LoopUsage(
            # 一次都没上报就留 None（缺数据），不要写成 0——0 会被当成"真的没消耗"
            prompt_tokens=prompt_total if reported_calls else None,
            completion_tokens=completion_total if reported_calls else None,
            reported_calls=reported_calls,
            calls=total_calls,
        )

    def _pause_for_approval(self, db: Session, state: _RunState, exc: ApprovalRequired) -> None:
        """保存现场：检查点进数据库，进程重启后审批依然有效。"""
        state.run.status = STATUS_WAITING_APPROVAL
        state.run.checkpoint = state.messages
        state.run.checkpoint_iteration = exc.iteration
        state.run.finished_at = None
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

    def _resume_state(self, db: Session, run: Run) -> _RunState:
        """从检查点还原运行状态。"""
        agent = db.get(Agent, run.agent_id) if run.agent_id else None
        conversation = db.get(Conversation, run.conversation_id) if run.conversation_id else None
        if agent is None or conversation is None:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                "无法恢复运行：Agent 或会话已不存在",
                status_code=409,
            )

        messages = list(run.checkpoint or [])
        mode = normalize_mode(conversation.mode)
        tool_specs = filter_tool_specs(
            self._available_tool_specs(db, agent_id=agent.id),
            mode=mode,
            read_only_names=self._read_only_tool_names(db, agent_id=agent.id),
        )
        # 续跑时同样要把 artifact.read 补回来：检查点里可能有被旁路的结果
        if self._conversation_has_offloaded(db, conversation_id=conversation.id):
            tool_specs = [*tool_specs, artifact_read_spec()]
        user_message = db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation.id, Message.role == "user")
            .order_by(Message.created_at.desc())
            .limit(1)
        ).first()
        if user_message is None:
            raise AppError(ErrorCode.INTERNAL_ERROR, "无法恢复运行：缺少用户消息", status_code=409)

        return _RunState(
            agent=agent,
            run=run,
            recorder=RunRecorder(db, run),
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
            tool_names=[spec["function"]["name"] for spec in tool_specs],
            messages=messages,
            # 续跑不重拼 system 提示，所以拿不到它的分项构成：
            # 分解里 system_parts_known 会是 False（system 总量照实量）。
            context_parts={},
            start_iteration=(run.checkpoint_iteration or 0) + 1,
        )

    async def resume(
        self,
        db: Session,
        run: Run,
        *,
        decision: str,
        actor: str,
        outcome: ToolCallOutcome | None = None,
        approved_call_id: str | None = None,
        reason: str | None = None,
    ) -> tuple[Message, Message]:
        """审批结束后续跑同一个 run。

        检查点最后一条是模型的 assistant(tool_calls) 消息；这一批里可能不止一个调用，
        所以要把**每个**调用都补上工具结果，否则真实模型会拒绝（tool_calls 缺结果）。
        被批准的那个用传入的 outcome，其余重新走网关（可能再次触发审批）。
        """
        state = self._resume_state(db, run)
        pending = state.messages[-1] if state.messages else {}
        calls = [
            ToolCall(
                id=item["id"],
                name=item["function"]["name"],
                arguments=json.loads(item["function"]["arguments"] or "{}"),
            )
            for item in pending.get("tool_calls", [])
        ]
        if not calls:
            raise AppError(ErrorCode.INTERNAL_ERROR, "检查点里没有待处理工具调用", status_code=409)

        for call in calls:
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
                resolved = await self._run_tool(db, state, call, state.start_iteration - 1)
            state.messages.append(self._tool_result_message(call, resolved))

        run.status = STATUS_RUNNING
        db.flush()

        try:
            answer, iterations, tool_calls, usage = await self._run_loop(db, state)
        except ApprovalRequired as exc:
            self._pause_for_approval(db, state, exc)
            raise

        return self._finish(
            db, state, answer=answer, iterations=iterations, tool_calls=tool_calls, usage=usage
        )

    async def _ensure_summary(
        self,
        db: Session,
        conversation: Conversation,
        agent: Agent,
        history: list[ChatMessage],
        system_prompt: str,
    ) -> str | None:
        """历史装不下时，把最老的一段压成摘要。

        三个条件都不满足就直接返回已有摘要（可能是 None，即走原来的整条丢弃）：
        还没被覆盖的消息够多、总长度确实超过触发线、以及摘要本身没失败。
        """
        if not settings.context_summary_enabled or not history:
            return conversation.summary

        keep = max(0, settings.context_summary_keep_messages)
        already = conversation.summary_message_count or 0
        pending_end = len(history) - keep
        # 还没攒够一批就不摘要：否则每轮都要多调一次模型，得不偿失
        if pending_end - already < max(1, keep):
            return conversation.summary

        total = sum(len(message.content) + _PER_MESSAGE_OVERHEAD for message in history)
        if total + len(system_prompt) <= settings.context_max_chars * settings.context_summary_trigger_ratio:
            return conversation.summary

        provider = self._provider or get_model_provider()
        try:
            summary = await summarize_history(
                provider,
                model=agent.model,
                messages=history[already:pending_end],
                previous_summary=conversation.summary,
                max_chars=settings.context_summary_max_chars,
            )
        except Exception:  # noqa: BLE001 - 摘要失败必须退回截断，不能拖垮对话
            logger.warning(
                "summarize failed, falling back to truncation",
                exc_info=True,
                extra={"fields": {"conversation_id": conversation.id}},
            )
            return conversation.summary

        conversation.summary = summary
        conversation.summary_message_count = pending_end
        db.flush()
        log_event(
            logger,
            "history summarized",
            conversation_id=conversation.id,
            summarized_messages=pending_end - already,
            summary_chars=len(summary),
        )
        return summary

    def _finish(
        self,
        db: Session,
        state: _RunState,
        *,
        answer: str,
        iterations: int,
        tool_calls: int,
        usage: _LoopUsage,
    ) -> tuple[Message, Message]:
        # 消息顺序依赖 created_at：Mock provider 几乎无耗时，两条消息可能落在同一微秒，
        # 导致用户消息与回复的顺序不稳定。这里强制让回复的时间戳严格晚于用户消息。
        assistant_created_at = now_utc()
        if assistant_created_at <= state.user_created_at:
            assistant_created_at = state.user_created_at + timedelta(microseconds=1)

        assistant_message = Message(
            conversation_id=state.run.conversation_id,
            role="assistant",
            content=answer,
            created_at=assistant_created_at,
        )
        db.add(assistant_message)
        # onupdate 只在 conversations 行本身被 UPDATE 时触发，而发消息只写 messages 表，
        # 因此必须显式推进 updated_at，否则会话列表按 updated_at 的排序永远反映不出新活动。
        conversation = db.get(Conversation, state.run.conversation_id)
        if conversation is not None:
            conversation.updated_at = now_utc()

        state.recorder.succeed(
            iterations=iterations,
            tool_calls=tool_calls,
            answer_chars=len(answer),
            prompt_chars=state.context.used_chars,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
        )
        db.commit()
        db.refresh(state.user_message)
        db.refresh(assistant_message)

        log_event(
            logger,
            "agent run completed",
            agent_id=state.agent.id,
            conversation_id=state.run.conversation_id,
            model=state.agent.model,
            answer_chars=len(answer),
            iterations=iterations,
            tool_calls=tool_calls,
        )
        return state.user_message, assistant_message

    @staticmethod
    def _fail(db: Session, state: _RunState, code: str, message: str) -> None:
        finalize_failure(
            db,
            run_id=state.run_id,
            error_code=code,
            error_message=message,
            fallback=state.fallback,
        )

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------

    async def _run_tool(
        self,
        db: Session,
        state: _RunState,
        call: ToolCall,
        iteration: int,
        on_log: Callable[[str, str], None] | None = None,
    ) -> tuple[ToolCallOutcome, str | None]:
        """执行一次工具调用。返回结果与「被旁路的结果文本」（未旁路时为 None）。"""
        recorded = 0

        def handle_log(stream: str, text: str) -> None:
            """记录一行执行日志，并转给上层（实时流）。

            落库的日志行数有上限：一个话痨工具打印几千行，不该把运行事件表
            灌满。实时流那边不限——那是给人看的，看多少都行。
            """
            nonlocal recorded
            if recorded < MAX_TOOL_LOG_EVENTS:
                recorded += 1
                state.recorder.event(
                    "tool.log",
                    iteration=iteration,
                    tool=call.name,
                    stream=stream,
                    text=text,
                )
            if on_log is not None:
                on_log(stream, text)

        outcome = await ToolGateway(db).invoke(
            run_id=state.run_id,
            tool_name=call.name,
            arguments=call.arguments,
            agent_id=state.agent.id,
            conversation_id=state.run.conversation_id,
            on_log=handle_log,
        )
        state.recorder.event(
            "tool.result",
            iteration=iteration,
            tool=call.name,
            status=outcome.status,
            error_code=outcome.error_code,
        )
        if outcome.status == STATUS_PENDING_APPROVAL:
            # 不执行、不当作失败：记下调用 id 后交给上层保存检查点并暂停运行
            approval = db.get(ToolApproval, outcome.approval_id) if outcome.approval_id else None
            if approval is not None:
                approval.call_id = call.id
                db.flush()
            raise ApprovalRequired(
                run_id=state.run_id,
                approval_id=outcome.approval_id or "",
                tool_name=call.name,
                iteration=iteration,
            )
        offloaded = self._maybe_offload(db, state, outcome, iteration=iteration)
        return outcome, offloaded

    def _maybe_offload(
        self,
        db: Session,
        state: _RunState,
        outcome: ToolCallOutcome,
        *,
        iteration: int,
    ) -> str | None:
        """结果过大时把它从模型上下文里剥离，并告诉模型怎么取回。

        **数据没丢**：完整结果仍在 `ToolInvocation.result` 里，模型可以用
        `artifact.read` 按需取回。返回被旁路的结果文本（未旁路时返回 None）。
        """
        serialized = serialize_result(outcome.result)
        if serialized is None:
            return None
        if not should_offload(status=outcome.status, serialized=serialized):
            return None

        invocation = db.get(ToolInvocation, outcome.invocation_id)
        if invocation is not None:
            invocation.offloaded = True
            invocation.result_chars = len(serialized)
            db.flush()

        # 模型看不到 artifact.read 就不会用它取回细节——
        # 工具规格必须在旁路发生的那一刻就补上，下一轮请求里它才存在。
        self._expose_artifact_read(state)
        state.recorder.event(
            "tool.result.offloaded",
            iteration=iteration,
            tool=outcome.tool_name,
            chars=len(serialized),
        )
        offload_span(outcome.tool_name, len(serialized))
        log_event(
            logger,
            "tool result offloaded",
            tool=outcome.tool_name,
            chars=len(serialized),
            invocation_id=outcome.invocation_id,
        )
        return serialized

    @staticmethod
    def _expose_artifact_read(state: _RunState) -> None:
        """把 artifact.read 加进本次运行的工具规格（已存在则不动）。"""
        if any(
            spec["function"]["name"] == ARTIFACT_READ_TOOL_NAME
            for spec in state.tool_specs
        ):
            return
        state.tool_specs.append(artifact_read_spec())
        state.tool_names.append(ARTIFACT_READ_TOOL_NAME)

    @staticmethod
    def _conversation_has_offloaded(db: Session, *, conversation_id: str) -> bool:
        """这个会话里是否出现过被旁路的结果。"""
        return bool(
            db.scalar(
                select(func.count())
                .select_from(ToolInvocation)
                .where(
                    ToolInvocation.conversation_id == conversation_id,
                    ToolInvocation.offloaded.is_(True),
                )
            )
        )

    @staticmethod
    def _read_only_tool_names(db: Session, *, agent_id: str) -> set[str]:
        """被显式标记为只读、且策略放行的工具名。"""
        engine = PolicyEngine(db)
        return {
            tool.name
            for tool in ToolRegistry(db).list_enabled()
            if tool.read_only and engine.evaluate(agent_id=agent_id, tool_name=tool.name).allowed
        }

    @staticmethod
    def _available_tool_specs(db: Session, *, agent_id: str) -> list[dict[str, Any]]:
        engine = PolicyEngine(db)
        specs: list[dict[str, Any]] = []
        for tool in ToolRegistry(db).list_enabled():
            if tool.name == ARTIFACT_READ_TOOL_NAME:
                # 平台能力，不跟着注册表一起暴露：
                # 只有真的存在旁路结果时才让模型看见它（见 _expose_artifact_read）
                continue
            if not engine.evaluate(agent_id=agent_id, tool_name=tool.name).allowed:
                continue
            specs.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description or tool.name,
                        "parameters": tool.input_schema
                        or {"type": "object", "additionalProperties": False},
                    },
                }
            )
        return specs

    @staticmethod
    def _assistant_tool_call_message(reply: ModelReply) -> dict[str, Any]:
        return {
            "role": "assistant",
            "content": reply.text or None,
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(call.arguments, ensure_ascii=False),
                    },
                }
                for call in reply.tool_calls
            ],
        }

    @staticmethod
    def _tool_result_message(
        call: ToolCall,
        outcome: ToolCallOutcome,
        offloaded: str | None = None,
    ) -> dict[str, Any]:
        # 把治理结论原样回灌给模型：被拒绝时它能看到原因并调整，而不是凭空成功。
        if offloaded is not None:
            # 结果过大：只给信封（状态 + 预览 + 引用），数据本体留在库里
            payload = build_envelope(
                invocation_id=outcome.invocation_id,
                serialized=offloaded,
            )
        else:
            payload: dict[str, Any] = {"status": outcome.status}
            if outcome.result is not None:
                payload["result"] = outcome.result
            if outcome.error_code is not None:
                payload["error"] = {
                    "code": outcome.error_code,
                    "message": outcome.error_message,
                }
        return {
            "role": "tool",
            "tool_call_id": call.id,
            "name": call.name,
            "content": json.dumps(payload, ensure_ascii=False),
        }
