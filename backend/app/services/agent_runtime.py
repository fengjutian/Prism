import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Iterable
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
    AgentRelease,
    Conversation,
    Message,
    Run,
    Team,
    ToolApproval,
    ToolInvocation,
    now_utc,
)
from app.schemas.dto import MessageRead
from app.services import agent_releases
from app.services.approvals import STATUS_PENDING_APPROVAL, ApprovalRequired
from app.services.context import (
    _PER_MESSAGE_OVERHEAD,
    ChatMessage,
    ContextBreakdown,
    ContextResult,
    build_breakdown,
    build_messages,
    context_breakdown,
    measure_tool_specs,
    trim_to_budget,
)
from app.services.conversation_modes import filter_tool_specs, mode_hint, normalize_mode
from app.services.executor_client import ExecutorLogLine
from app.services.memory import retrieve_block
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_connection import require_vision_model
from app.services.model_providers.model_gateway import (
    ModelProvider,
    ModelReply,
    StreamDone,
    TextDelta,
    ToolCall,
    get_model_provider,
)
from app.services.model_providers.registry import get_registry
from app.services.policy import PolicyEngine
from app.services.quota import QuotaScope, estimate_tokens
from app.services.run_stream import get_run_hub
from app.services.runs import (
    STATUS_RUNNING,
    STATUS_WAITING_APPROVAL,
    RunRecorder,
    finalize_failure,
)
from app.services.skills import compose_system_prompt_parts
from app.services.summarizer import summarize_history
from app.services.teams import context_block as team_context_block
from app.services.tooling.tool_gateway import ToolCallOutcome, ToolGateway
from app.services.tooling.tool_offload import (
    ARTIFACT_READ_TOOL_NAME,
    artifact_read_spec,
    build_envelope,
    offload_span,
    serialize_result,
    should_offload,
)
from app.services.tooling.tool_registry import ToolRegistry
from app.services.workspace_image import collect_workspace_images, to_image_url

logger = logging.getLogger(__name__)


def max_iterations_message(limit: int) -> str:
    return (
        "（已达到单次运行的工具调用轮次上限，未能给出最终回答。"
        f"上限为 {limit} 轮，请缩小任务范围后重试。）"
    )


def budget_exhausted_message(limit: int) -> str:
    """运行预算用尽时的收尾说明。

    这是**保险丝**，不是错误：运行状态仍然是 succeeded。
    """
    return (
        "（本次运行的 token 预算已用尽，已停止继续调用工具。"
        f"预算上限为 {limit} token，请缩小任务范围后重试。）"
    )


def resolved_provider_id(model: str) -> str | None:
    """这个逻辑模型会打到哪个上游（按路由规则）。

    视觉能力要按**实际上游**判断：能力标记允许按 "上游/模型" 配置，
    同一个逻辑 id 在两个上游上能力不同时，只有知道打到谁才判得准。
    """
    try:
        route = get_registry().route_for(model)
    except Exception:  # noqa: BLE001 - 路由坏了不该挡住普通对话
        return None
    return route.provider if route is not None else None


def _artifact_ids_of(outcomes: Iterable[ToolCallOutcome]) -> list[str]:
    """从工具结果里挑出产物 id。

    执行器的结果元数据里带 `artifact_id`（见 tool_executor 的产物清单），
    它是**唯一**合法的图片来源——字节只能从登记过的产物里取。
    """
    artifact_ids: list[str] = []
    for outcome in outcomes:
        result = outcome.result
        if not isinstance(result, dict):
            continue
        artifacts = result.get("artifacts")
        if not isinstance(artifacts, list):
            continue
        for item in artifacts:
            if not isinstance(item, dict):
                continue
            artifact_id = str(item.get("artifact_id") or "")
            if artifact_id:
                artifact_ids.append(artifact_id)
    return artifact_ids


@dataclass
class _RunState:
    """一次运行的共享状态：流式与非流式走同一套准备与收尾。"""

    # 发布生效时这里装的是发布快照，不是 ORM 对象（见 agent_releases.EffectiveAgent）
    agent: Agent | agent_releases.EffectiveAgent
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
    # 本次运行收到的执行器日志字符数（增量文本不落库，只留汇总）
    log_chars: int = 0
    # 模型上报的 token 合计。None = 模型没上报（**不是** 0）。
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    # 有没有哪一轮模型没上报 token——有一轮缺，这次运行的合计就不可信。
    tokens_complete: bool = True
    # system 提示词的构成（agent / skills / mode / memory / summary 的字符数），
    # 用于回答「system 里的空间被谁吃了」。续跑时拿不到原始拼装过程，
    # 留空——分解里 system_parts_known 会标 False。
    context_parts: dict[str, int] = field(default_factory=dict)
    # 实际服务这次运行的上游（AI 网关写回）。空表示还没调过模型。
    provider_id: str = ""
    # token 来源：reported（模型上报）/ reserved（没上报，按预留额记账）。
    usage_source: str = ""
    # 预估消耗的 token 合计。模型没上报时用它做运行预算判断——
    # 宁可早停（保险丝），也不要让一次死循环烧穿账户。
    estimated_tokens: int = 0


def _accumulate_usage(state: _RunState, reply: ModelReply) -> None:
    """把这一轮模型上报的 token 累加到运行状态。

    没有上报就是**缺数据**，不是 0：写 0 会被报表当成「这次真的没消耗」。
    任何一轮没上报，这次运行的 token 合计就不可信 → 标成不完整，
    结束时写 None（而不是一个偏小的数字）。

    `usage_source` 是**粘性**的：只要有一轮是 reserved，整次运行就是 reserved。
    混着记会让「哪些消耗是估的」这个问题没有答案。
    """
    if reply.provider_id:
        state.provider_id = reply.provider_id
    if reply.usage_source:
        if state.usage_source == "reserved" or reply.usage_source == "reserved":
            state.usage_source = "reserved"
        else:
            state.usage_source = reply.usage_source
    if reply.prompt_tokens is None or reply.completion_tokens is None:
        state.tokens_complete = False
        return
    state.prompt_tokens = (state.prompt_tokens or 0) + reply.prompt_tokens
    state.completion_tokens = (state.completion_tokens or 0) + reply.completion_tokens


class AgentRuntime:
    """Agent Loop 的唯一编排点：拼上下文 → 调模型 → 治理工具 → 落库。

    provider 可注入，便于测试替换；默认按配置读取。
    """

    def __init__(self, provider: ModelProvider | None = None) -> None:
        self._provider = provider

    def _build_gateway(
        self,
        db: Session,
        *,
        run_id: str,
        agent_id: str | None,
        key_id: str | None,
    ) -> Gateway:
        """构造本次运行用的网关。

        三件事在这里汇合：**选路**（哪个上游）、**韧性**（重试/熔断/兜底）、
        **配额**（按 key/agent/tenant 预留额度）。

        `default_provider_factory` 指向模块级的 `get_model_provider`：
        它既是「没配多上游时的等价单上游」，也是**测试注入点**
        （既有测试替换 `agent_runtime.get_model_provider`）——这个钩子不能丢。

        `db` 传给网关是为了让配额读写**共用调用方的事务**：
        另开连接会跟调用方抢 SQLite 的写锁（见 services/quota.py 的「事务边界」）。
        """
        scope = QuotaScope(
            key_id=key_id,
            agent_id=agent_id,
            tenant_id=current_tenant(),
        )
        return Gateway(
            scope=scope,
            run_id=run_id,
            provider_override=self._provider,
            default_provider_factory=lambda: get_model_provider(),
            db=db,
        )

    @staticmethod
    def _budget_used_tokens(state: _RunState) -> int:
        """这次运行已经消耗了多少 token（能算准就算准，算不准用预估）。

        模型上报了就用真实值；没上报就用预估值——预估值偏大，
        宁可早停。这是保险丝，不是计费。
        """
        if state.tokens_complete and state.prompt_tokens is not None:
            return (state.prompt_tokens or 0) + (state.completion_tokens or 0)
        return state.estimated_tokens

    def _budget_exhausted(self, state: _RunState) -> bool:
        """这次运行是否已经烧穿 token 预算。"""
        limit = settings.max_tokens_per_run
        if limit <= 0:
            return False
        return self._budget_used_tokens(state) >= limit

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
        image_urls: tuple[str, ...] = (),
    ) -> tuple[Message, Message]:
        """非流式入口：在外面套一层 span 与指标，主体逻辑在 _respond。"""
        started = time.perf_counter()
        outcome = "failed"
        with span("agent.run") as current:
            current.set_attribute("tenant.id", current_tenant())
            try:
                result = await self._respond(
                    db, conversation, user_content, current, mode=mode, image_urls=image_urls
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
        image_urls: tuple[str, ...] = (),
    ) -> tuple[Message, Message]:
        state = await self._start(db, conversation, user_content, mode=mode, image_urls=image_urls)
        current.set_attribute("agent.id", state.agent.id)
        current.set_attribute("run.id", state.run_id)
        current.set_attribute("model", state.agent.model)
        try:
            answer, iterations, tool_call_count = await self._run_loop(db, state)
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
        image_urls: tuple[str, ...] = (),
    ) -> AsyncIterator[dict[str, Any]]:
        """流式入口：套一层 span 与指标，主体逻辑在 _respond_stream。"""
        started = time.perf_counter()
        outcome = "failed"
        with span("agent.run", **{"agent.stream": True}) as current:
            current.set_attribute("tenant.id", current_tenant())
            try:
                async for event in self._respond_stream(
                    db, conversation, user_content, current, mode=mode, image_urls=image_urls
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
        image_urls: tuple[str, ...] = (),
    ) -> AsyncIterator[dict[str, Any]]:
        """逐事件产出，最后落库。

        事件：run.started / delta / tool.call / tool.result / completed / error。
        与非流式共用 _start/_finish，保证两条路径的行为不会分叉。
        """
        state = await self._start(db, conversation, user_content, mode=mode, image_urls=image_urls)
        current.set_attribute("agent.id", state.agent.id)
        current.set_attribute("run.id", state.run_id)
        current.set_attribute("model", state.agent.model)
        try:
            yield {"type": "run.started", "run_id": state.run_id}

            gateway = self._build_gateway(
                db,
                run_id=state.run_id,
                agent_id=state.agent.id if state.agent else None,
                key_id=principal_key_id_var.get(),
            )
            answer = ""
            iterations = 0
            tool_call_count = 0

            for iteration in range(1, max(1, settings.max_tool_iterations) + 1):
                iterations = iteration
                state.recorder.event(
                    "model.request",
                    iteration=iteration,
                    message_count=len(state.messages),
                    tools=state.tool_names,
                    # `context` 是预算口径的占用分解（契约字段）；
                    # `context_breakdown` 是分项字符统计（前端运行页用）。
                    context=self._context_breakdown(state).to_dict(),
                    context_breakdown=context_breakdown(state.messages, state.tool_specs),
                    streaming=True,
                )

                streamed: list[str] = []
                reply = ModelReply()
                with span(
                    "model.request",
                    iteration=iteration,
                    model=state.agent.model,
                    streaming=True,
                ) as model_span:
                    async for event in gateway.stream(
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
                    _accumulate_usage(state, reply)
                    state.estimated_tokens += estimate_tokens(state.messages)

                state.recorder.event(
                    "model.response",
                    iteration=iteration,
                    text_chars=len(reply.text),
                    tool_calls=[call.name for call in reply.tool_calls],
                )

                # 运行预算（保险丝）：与流式路径同一套判断。
                if self._budget_exhausted(state):
                    state.recorder.event(
                        "run.budget_exhausted",
                        iteration=iteration,
                        used_tokens=self._budget_used_tokens(state),
                        limit=settings.max_tokens_per_run,
                    )
                    answer = reply.text or "".join(streamed) or budget_exhausted_message(
                        settings.max_tokens_per_run
                    )
                    break

                if not reply.tool_calls:
                    answer = reply.text or "".join(streamed)
                    break

                state.messages.append(self._assistant_tool_call_message(reply))
                outcomes: list[ToolCallOutcome] = []
                for call in reply.tool_calls:
                    tool_call_count += 1
                    yield {"type": "tool.call", "tool": call.name, "arguments": call.arguments}
                    outcome, offloaded = await self._run_tool(db, state, call, iteration)
                    outcomes.append(outcome)
                    yield {
                        "type": "tool.result",
                        "tool": call.name,
                        "status": outcome.status,
                        "error_code": outcome.error_code,
                        # SSE 保持全量：帧不占上下文预算，调试时也能看到原始结果。
                        # 旁路只影响「给模型看什么」。
                        "result": outcome.result,
                        # 插件声明的前端渲染器名（空串 = 前端用默认渲染器）。
                        "renderer": outcome.renderer,
                    }
                    state.messages.append(self._tool_result_message(call, outcome, offloaded))
                await self._attach_workspace_images(db, state, outcomes, iteration=iteration)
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
        image_urls: tuple[str, ...] = (),
    ) -> _RunState:
        agent = db.get(Agent, conversation.agent_id)
        if agent is None:
            raise AppError(ErrorCode.NOT_FOUND, "Agent not found", status_code=404)
        # 发布 / 灰度：这一轮跑哪一版由发布决定，不由「Agent 表当前值」决定。
        # 同一个 conversation_id always 落在同一条发布上（见 agent_releases.bucket_of）。
        release = agent_releases.resolve_release(db, agent.id, conversation.id)
        effective = agent_releases.effective_agent(agent, release)
        if image_urls:
            require_vision_model(effective.model, resolved_provider_id(effective.model))

        run_id = run_id_var.get() or f"run_{uuid4().hex}"
        key_id = principal_key_id_var.get()
        fallback = {
            "agent_id": agent.id,
            "conversation_id": conversation.id,
            "key_id": key_id,
            "model": effective.model,
            "release_id": effective.release_id,
        }

        run = Run(id=run_id, status=STATUS_RUNNING, started_at=now_utc(), **fallback)
        db.add(run)
        db.flush()

        recorder = RunRecorder(db, run)
        # 单次请求可临时覆盖；否则用会话上的粘性设置；再否则回落默认值。
        resolved_mode = normalize_mode(mode or conversation.mode, default=settings.default_conversation_mode)

        system_prompt, applied_skills, skills_chars = compose_system_prompt_parts(db, effective)
        hint = mode_hint(resolved_mode)
        if hint:
            system_prompt = f"{system_prompt}\n\n{hint}".strip()

        # 团队会话：把成员清单注入系统提示词。边界（只能派给成员）不在这里，
        # 在网关里强制——提示词只是建议。
        team = db.get(Team, conversation.team_id) if conversation.team_id else None
        team_chars = 0
        if team is not None:
            block = team_context_block(db, team)
            system_prompt = f"{system_prompt}\n\n{block}".strip()
            team_chars = len(block)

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
                system_prompt = f"{system_prompt}\n\n{memory_block}".strip()
                memory_chars = len(memory_block)
                log_event(
                    logger,
                    "memory injected",
                    conversation_id=conversation.id,
                    memory_chars=len(memory_block),
                )

        # system 提示词的构成——占用分解要能回答「空间被谁吃了」
        context_parts: dict[str, int] = {
            "agent": len(effective.system_prompt or ""),
            "skills": skills_chars,
            "mode": len(hint) if hint else 0,
            "memory": memory_chars,
            # 团队清单也占 system 预算；不单列分项，但要让它可解释
            "team": team_chars,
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

        summary = await self._ensure_summary(
            db, conversation, agent, history, system_prompt, run_id=run_id
        )
        context_parts["summary"] = len(summary) if summary else 0
        context = build_messages(
            system_prompt, history, settings.context_max_chars, summary=summary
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
        if image_urls:
            if not messages or messages[-1]["role"] != "user":
                messages.append({"role": "user", "content": ""})
            messages[-1]["image_urls"] = image_urls

        log_event(
            logger,
            "agent run started",
            agent_id=agent.id,
            conversation_id=conversation.id,
            model=effective.model,
            mode=resolved_mode,
            context_messages=len(context.messages),
            available_tools=tool_names,
            hidden_tools=len(all_specs) - len(tool_specs),
        )

        state = _RunState(
            agent=effective,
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
            model=effective.model,
            skills=applied_skills,
            mode=resolved_mode,
            release_id=effective.release_id,
            team_id=team.id if team is not None else None,
            context=self._context_breakdown(state).to_dict(),
        )
        return state

    def _context_breakdown(self, state: _RunState) -> ContextBreakdown:
        """算当前这一次请求的上下文占用分解。

        量的是**即将发给模型的消息**（`state.messages`），不是历史装载结果——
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

    def _trim_context(self, state: _RunState) -> None:
        """请求前把上下文裁回预算内。

        `CONTEXT_MAX_CHARS` 只管**初始装载**——工具循环里累积的工具结果
        从来不受它约束（它们不是历史，是本次运行新产生的），
        一次大结果就能把实际请求撑到模型窗口之外。

        这里补上那道闸：超了就裁，裁完再发。裁剪的合法性由
        `trim_to_budget` 保证——assistant 的工具调用消息与它的 tool 结果
        **成对**处理，不会拆散成非法序列。

        裁剪是不可逆的，所以只在真的超预算时才动刀（`trim_to_budget`
        内部会先判断）。裁掉的整组工具结果模型还能通过 `artifact.read`
        之类的旁路取回，但**历史消息**是拿不回来的。
        """
        if not settings.context_tool_loop_trim_enabled:
            return
        outcome = trim_to_budget(state.messages, budget_chars=settings.context_max_chars)
        if not outcome.changed:
            return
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
        log_event(
            logger,
            "context trimmed in tool loop",
            run_id=state.run_id,
            dropped_tool_groups=outcome.dropped_tool_groups,
            truncated_tool_results=outcome.truncated_tool_results,
            dropped_history_messages=outcome.dropped_history_messages,
            saved_chars=outcome.saved_chars,
            used_chars=outcome.used_chars,
            max_chars=settings.context_max_chars,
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

    async def _run_loop(self, db: Session, state: _RunState) -> tuple[str, int, int]:
        """模型 ⇄ 工具循环。需要审批时抛 ApprovalRequired，由调用方保存现场。"""
        gateway = self._build_gateway(
            db,
            run_id=state.run_id,
            agent_id=state.agent.id if state.agent else None,
            key_id=principal_key_id_var.get(),
        )
        answer = ""
        iterations = state.start_iteration
        tool_call_count = 0

        for offset in range(max(1, settings.max_tool_iterations)):
            iteration = state.start_iteration + offset
            iterations = iteration
            # 请求前先把上下文裁回预算内——裁完才是真正发出去的那份。
            self._trim_context(state)
            state.recorder.event(
                "model.request",
                iteration=iteration,
                message_count=len(state.messages),
                tools=state.tool_names,
                # `context` 是预算口径的占用分解（契约字段）；
                # `context_breakdown` 是分项字符统计（前端运行页用）。
                context=self._context_breakdown(state).to_dict(),
                context_breakdown=context_breakdown(state.messages, state.tool_specs),
            )
            with span("model.request", iteration=iteration, model=state.agent.model) as model_span:
                reply = await gateway.generate(
                    model=state.agent.model,
                    messages=state.messages,
                    tools=state.tool_specs or None,
                )
                model_span.set_attribute("reply.text_chars", len(reply.text))
                model_span.set_attribute("reply.tool_calls", len(reply.tool_calls))
            _accumulate_usage(state, reply)
            state.estimated_tokens += estimate_tokens(state.messages)
            state.recorder.event(
                "model.response",
                iteration=iteration,
                text_chars=len(reply.text),
                tool_calls=[call.name for call in reply.tool_calls],
            )

            # 运行预算（保险丝）：超了就停下工具循环，用当前回答收尾。
            # 这是**软**上限——不是错误，运行状态仍然算 succeeded。
            if self._budget_exhausted(state):
                state.recorder.event(
                    "run.budget_exhausted",
                    iteration=iteration,
                    used_tokens=self._budget_used_tokens(state),
                    limit=settings.max_tokens_per_run,
                )
                answer = reply.text or budget_exhausted_message(settings.max_tokens_per_run)
                break

            if not reply.tool_calls:
                answer = reply.text
                break

            state.messages.append(self._assistant_tool_call_message(reply))
            outcomes: list[ToolCallOutcome] = []
            for call in reply.tool_calls:
                tool_call_count += 1
                outcome, offloaded = await self._run_tool(db, state, call, iteration)
                outcomes.append(outcome)
                state.messages.append(self._tool_result_message(call, outcome, offloaded))
            await self._attach_workspace_images(db, state, outcomes, iteration=iteration)
        else:
            log_event(
                logger,
                "tool loop hit max iterations",
                level=logging.WARNING,
                max_iterations=settings.max_tool_iterations,
            )
            answer = max_iterations_message(max(1, settings.max_tool_iterations))

        return answer, iterations, tool_call_count

    def _pause_for_approval(self, db: Session, state: _RunState, exc: ApprovalRequired) -> None:
        """保存现场：检查点进数据库，进程重启后审批依然有效。"""
        state.run.status = STATUS_WAITING_APPROVAL
        state.run.checkpoint = [
            {key: value for key, value in message.items() if key != "image_urls"}
            for message in state.messages
        ]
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

        # 续跑必须沿用**当初那条发布**：按当前流量重新分流会让一次审批后的运行
        # 悄悄换到另一版，检查点里的上下文与模型就对不上了。
        release = (
            db.get(AgentRelease, run.release_id) if run.release_id else None
        )
        effective = agent_releases.effective_agent(agent, release)

        return _RunState(
            agent=effective,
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
            start_iteration=(run.checkpoint_iteration or 0) + 1,
            # 续跑要接着之前那几轮的 token 累计——暂停前已经记在 Run 行上了。
            prompt_tokens=run.prompt_tokens,
            completion_tokens=run.completion_tokens,
            tokens_complete=run.prompt_tokens is not None,
            # 预估消耗也接着来：挂起前那几轮已经烧掉的额度不该被忘掉，
            # 否则运行预算会在续跑时被"重置"一次。
            estimated_tokens=estimate_tokens(messages),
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
            answer, iterations, tool_calls = await self._run_loop(db, state)
        except ApprovalRequired as exc:
            self._pause_for_approval(db, state, exc)
            raise

        return self._finish(
            db, state, answer=answer, iterations=iterations, tool_calls=tool_calls
        )

    async def _ensure_summary(
        self,
        db: Session,
        conversation: Conversation,
        agent: Agent,
        history: list[ChatMessage],
        system_prompt: str,
        *,
        run_id: str,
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

        # 摘要压缩也是一次模型调用：必须走网关。
        # 否则它就是一条绕过配额的暗路——「一次运行调了 6 次模型」，
        # 配额只看得见其中 5 次。
        gateway = self._build_gateway(
            db,
            run_id=run_id,
            agent_id=agent.id,
            key_id=principal_key_id_var.get(),
        )
        try:
            summary = await summarize_history(
                gateway,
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

        # 实际服务这次运行的上游与 token 来源。
        # provider_id 与 model 分开记：model 是**逻辑**模型 id（报表口径不变），
        # provider_id 是这次实际打到谁——换路由不会污染历史报表。
        # 续跑时只在拿到新值时覆盖：挂起前那一段的上游信息要留着。
        if state.provider_id:
            state.run.provider_id = state.provider_id
        if state.usage_source:
            state.run.usage_source = state.usage_source

        state.recorder.succeed(
            iterations=iterations,
            tool_calls=tool_calls,
            answer_chars=len(answer),
            prompt_chars=state.context.used_chars,
            prompt_tokens=state.prompt_tokens if state.tokens_complete else None,
            completion_tokens=state.completion_tokens if state.tokens_complete else None,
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
    ) -> tuple[ToolCallOutcome, str | None]:
        """执行一次工具调用。返回结果与「被旁路的结果文本」（未旁路时为 None）。"""
        outcome = await ToolGateway(db).invoke(
            run_id=state.run_id,
            tool_name=call.name,
            arguments=call.arguments,
            agent_id=state.agent.id,
            conversation_id=state.run.conversation_id,
            on_log=self._tool_log_sink(state, call),
        )
        state.recorder.event(
            "tool.result",
            iteration=iteration,
            tool=call.name,
            status=outcome.status,
            error_code=outcome.error_code,
        )
        if state.log_chars:
            # 增量日志不落库，只记一条汇总：重连方知道「有过这些输出」，
            # 但拿不回全文——这一点与模型 delta 的规矩一致。
            state.recorder.event(
                "tool.log.summary",
                iteration=iteration,
                tool=call.name,
                chars=state.log_chars,
            )
            state.log_chars = 0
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

    async def _attach_workspace_images(
        self,
        db: Session,
        state: _RunState,
        outcomes: list[ToolCallOutcome],
        *,
        iteration: int,
    ) -> None:
        """把工具在工作区产出的图片回灌给模型（下一轮就能看见）。

        字节只在构造模型请求的那一刻存在：不落库、不进会话历史、
        也不进 `ToolInvocation.result`。视觉模型不可用时**安静跳过**——
        不报错、不中断这次运行。
        """
        if not settings.workspace_image_enabled:
            return
        artifact_ids = _artifact_ids_of(outcomes)
        if not artifact_ids:
            return
        try:
            require_vision_model(
                state.agent.model, resolved_provider_id(state.agent.model)
            )
        except AppError:
            # 模型吃不了图片 → 这一轮就不带图，工具结果的回灌不受影响
            return
        images = collect_workspace_images(db, artifact_ids)
        if not images:
            return
        paths = "、".join(image.path for image in images)
        state.messages.append(
            {
                "role": "user",
                "content": f"工具在工作区产出了以下图片，请查看后继续：{paths}",
                # image_urls 只活在内存里：provider 会把它展开成多模态内容块，
                # 检查点落库前会被剥掉（见 _pause_for_approval）
                "image_urls": [to_image_url(image) for image in images],
            }
        )
        state.recorder.event(
            "workspace.image.attached",
            iteration=iteration,
            count=len(images),
            paths=[image.path for image in images],
        )

    def _tool_log_sink(
        self, state: _RunState, call: ToolCall
    ) -> Callable[[ExecutorLogLine], None]:
        """构造工具日志的接收端。

        执行器在容器运行期间逐行吐出输出，这里把它们：
        1. 投到本次运行的 SSE 通道（前端立刻能看见）；
        2. 记一条 RunEvent（重连后仍知道发生过什么）。

        **增量文本不落库**（与模型 delta 同一条规矩）：日志可能有几十万行，
        全存进 RunEvent 会把库撑爆。这里只留一条汇总事件。
        """

        def _sink(line: ExecutorLogLine) -> None:
            channel = get_run_hub().get(state.run_id)
            if channel is not None:
                channel.publish(
                    {
                        "type": "tool.log",
                        "tool": call.name,
                        "stream": line.stream,
                        "text": line.text,
                    }
                )
            state.log_chars += len(line.text)

        return _sink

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
