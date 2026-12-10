import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Iterable
from datetime import timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core import runtime_config
from app.core.config import settings
from app.core.errors import AppError
from app.core.logging import log_event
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
from app.services.agents import semantic_cache
from app.services.agents.run_checkpoint import prepare_approval_resume
from app.services.agents.run_preparation import prepare_run, resolved_provider_id
from app.services.agents.run_state import RunState
from app.services.agents.run_tools import apply_tool_search, tool_result_message
from app.services.artifacts.workspace_image import collect_workspace_images, to_image_url
from app.services.conversations import conversation_history
from app.services.conversations.word_export import requests_word, word_delivery_link
from app.services.execution.executor_client import ExecutorLogLine
from app.services.execution.run_stream import get_run_hub
from app.services.execution.runs import (
    finalize_failure,
)
from app.services.governance.approvals import STATUS_PENDING_APPROVAL, ApprovalRequired
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_connection import require_vision_model
from app.services.model_providers.model_gateway import (
    ModelProvider,
    ModelReply,
    ToolCall,
    get_model_provider,
)
from app.services.tooling.tool_gateway import (
    STATUS_SUCCEEDED,
    ToolCallOutcome,
    ToolGateway,
)
from app.services.tooling.tool_offload import (
    artifact_tool_specs,
    offload_span,
    serialize_result,
    should_offload,
)
from app.services.tooling.tool_search import (
    TOOL_SEARCH_NAME,
    spec_name,
)
from app.services.tooling.tool_search import (
    search as search_tools,
)
from app.services.usage_reporting.quota import QuotaScope

logger = logging.getLogger(__name__)


def max_iterations_message(limit: int) -> str:
    return (
        f"（已达到单次运行的工具调用轮次上限 {limit} 轮，运行已停止，未能给出最终回答。"
        "如需继续，请确认继续执行。）"
    )


def budget_exhausted_message(limit: int) -> str:
    """运行预算用尽时的收尾说明。

    这是**保险丝**，不是错误：运行状态仍然是 succeeded。
    """
    return f"（本次运行的 token 预算已用尽，已停止继续调用工具。预算上限为 {limit} token，请缩小任务范围后重试。）"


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


def build_run_gateway(
    db: Session,
    *,
    run_id: str,
    agent_id: str | None,
    key_id: str | None,
    provider: ModelProvider | None = None,
) -> Gateway:
    """构造一次运行/一次模型调用用的网关。

    选路（上游）、韧性（重试/熔断/兜底）与配额（按 key/agent/tenant 预留）
    在这里汇合。斜杠命令 `/compact` 也要走这里——否则它就是一条绕过配额的暗路。

    `db` 传给网关是为了让配额读写**共用调用方的事务**：另开连接会跟调用方
    抢 SQLite 的写锁（见 services/usage_reporting/quota.py 的「事务边界」）。
    """
    scope = QuotaScope(
        key_id=key_id,
        agent_id=agent_id,
        tenant_id=current_tenant(),
    )
    return Gateway(
        scope=scope,
        run_id=run_id,
        provider_override=provider,
        default_provider_factory=lambda: get_model_provider(),
        db=db,
    )


class AgentRuntime:
    """Agent Loop 的唯一编排点：拼上下文 → 调模型 → 治理工具 → 落库。

    provider 可注入，便于测试替换；默认按配置读取。
    """

    _apply_tool_search = staticmethod(apply_tool_search)
    _tool_result_message = staticmethod(tool_result_message)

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
        """本次运行用的网关（委托给模块级 `build_run_gateway`）。"""
        return build_run_gateway(
            db,
            run_id=run_id,
            agent_id=agent_id,
            key_id=key_id,
            provider=self._provider,
        )

    @staticmethod
    def _budget_used_tokens(state: RunState) -> int:
        """这次运行已经消耗了多少 token（能算准就算准，算不准用预估）。

        模型上报了就用真实值；没上报就用预估值——预估值偏大，
        宁可早停。这是保险丝，不是计费。
        """
        if state.tokens_complete and state.prompt_tokens is not None:
            return (state.prompt_tokens or 0) + (state.completion_tokens or 0)
        return state.estimated_tokens

    def _budget_exhausted(self, state: RunState) -> bool:
        """这次运行是否已经烧穿 token 预算。"""
        limit = runtime_config.get_setting("max_tokens_per_run")
        if limit <= 0:
            return False
        return self._budget_used_tokens(state) >= limit

    def _cache_eligible(self, db: Session, state: RunState) -> bool:
        """语义缓存是否适用：无工具、无记忆/团队、无图片/附件、Agent 显式开启。"""
        if state.start_iteration != 1 or state.run.knowledge_citations or state.run.knowledge_filters:
            return False
        agent = db.get(Agent, state.agent.id)
        return semantic_cache.is_cacheable(
            agent=agent,
            tool_names=state.tool_names,
            memory_chars=state.memory_chars,
            team_chars=state.team_chars,
            has_images=state.has_images,
            content=state.user_content,
        )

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
        parent_run_id: str | None = None,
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
                    image_urls=image_urls,
                    parent_run_id=parent_run_id,
                )
                outcome = "succeeded"
                return result
            finally:
                current.set_attribute("run.status", outcome)
                record_run(status=outcome, duration_ms=(time.perf_counter() - started) * 1000)

    async def _respond(
        self,
        db: Session,
        conversation: Conversation,
        user_content: str,
        current,
        *,
        mode: str | None = None,
        image_urls: tuple[str, ...] = (),
        parent_run_id: str | None = None,
    ) -> tuple[Message, Message]:
        state = await prepare_run(
            db,
            conversation,
            user_content,
            build_gateway=self._build_gateway,
            mode=mode,
            image_urls=image_urls,
            parent_run_id=parent_run_id,
        )
        current.set_attribute("agent.id", state.agent.id)
        current.set_attribute("run.id", state.run_id)
        current.set_attribute("model", state.agent.model)
        # 与流式入口共用同一条循环：差别只在「怎么消费这条流」。
        from app.services.agents.agent_harness import HarnessRun

        return await HarnessRun(self, db, state).run()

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
                record_run(status=outcome, duration_ms=(time.perf_counter() - started) * 1000)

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

        与非流式入口跑的是**同一条循环**（`app.harness.agent_loop`），
        这里只负责把事件翻译成 SSE 帧——事件编码集中在适配器一处。
        """
        state = await prepare_run(
            db, conversation, user_content, build_gateway=self._build_gateway, mode=mode, image_urls=image_urls
        )
        current.set_attribute("agent.id", state.agent.id)
        current.set_attribute("run.id", state.run_id)
        current.set_attribute("model", state.agent.model)
        from app.services.agents.agent_harness import HarnessRun

        async for frame in HarnessRun(self, db, state).stream():
            yield frame

    # ------------------------------------------------------------------
    # 审批续跑与收尾
    # ------------------------------------------------------------------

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

        检查点保留最近的 assistant(tool_calls) 消息及已完成的工具结果。
        复用已完成的结果，被批准的调用使用传入的 outcome，剩余调用由网关处理。
        """
        state = await prepare_approval_resume(
            db,
            run,
            decision=decision,
            outcome=outcome,
            approved_call_id=approved_call_id,
            reason=reason,
            run_tool=self._run_tool,
        )

        # 续跑与非流式对话共用同一条循环：只是起始轮次不同。
        from app.services.agents.agent_harness import HarnessRun

        return await HarnessRun(self, db, state).run()

    def _finish(
        self,
        db: Session,
        state: RunState,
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

        message_id = str(uuid4())
        word_link = (
            word_delivery_link(state.run.conversation_id, message_id)
            if answer.strip() and requests_word(state.user_content)
            else ""
        )
        assistant_message = Message(
            id=message_id,
            conversation_id=state.run.conversation_id,
            role="assistant",
            content=answer + word_link,
            citations=[
                citation for citation in state.run.knowledge_citations or [] if f"[{citation['label']}]" in answer
            ],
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

        # 长期记忆捕获：这一轮写成 L0 证据；提炼交给后台线程。
        # 捕获失败只记日志——记忆坏了不能影响回复。
        if runtime_config.get_setting("memory_capture_enabled") and conversation is not None:
            try:
                from app.services.memory_store import extract_worker
                from app.services.memory_store.library import capture_turn

                captured = capture_turn(
                    tenant_id=conversation.tenant_id,
                    agent_id=conversation.agent_id,
                    session_id=conversation.id,
                    user=state.user_content,
                    assistant=answer,
                )
                model = str(runtime_config.get_setting("memory_extract_model") or "") or str(
                    getattr(state.agent, "model", "") or ""
                )
                if captured and runtime_config.get_setting("memory_extract_enabled") and model:
                    extract_worker.enqueue(
                        tenant_id=conversation.tenant_id,
                        agent_id=conversation.agent_id,
                        session_id=conversation.id,
                        model=model,
                    )
            except Exception:
                logger.warning("memory capture hook failed", exc_info=True)

        # 一轮对话完成：存一版会话快照。版本化失败不能把已成功的运行带崩。
        try:
            conversation_history.auto_version(
                db,
                conversation,
                run_id=state.run.id,
                created_by="system",
            )
            db.commit()
        except Exception:
            db.rollback()
            logger.warning("conversation version snapshot failed", exc_info=True)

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
    def _fail(
        db: Session, state: RunState, code: str, message: str, *, discard_user_message: bool = False
    ) -> None:
        finalize_failure(
            db,
            run_id=state.run_id,
            error_code=code,
            error_message=message,
            fallback=state.fallback,
            discard_message_id=state.user_message.id if discard_user_message else None,
        )

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------

    async def _run_tool(
        self,
        db: Session,
        state: RunState,
        call: ToolCall,
        iteration: int,
    ) -> tuple[ToolCallOutcome, str | None]:
        """执行一次工具调用。返回结果与「被旁路的结果文本」（未旁路时为 None）。"""
        if call.name == TOOL_SEARCH_NAME and state.deferred_specs:
            # tool_search 是**运行内**的动作：只改本轮工具列表，不落库、不过治理链。
            # 被它加载出来的工具下一次调用照常走网关（policy / 配额 / 审批全都不变）。
            return await self._run_tool_search(state, call, iteration), None
        outcome = await ToolGateway(db).invoke(
            run_id=state.run_id,
            tool_name=call.name,
            arguments=call.arguments,
            agent_id=state.agent.id,
            conversation_id=state.run.conversation_id,
            offered_tools=state.tool_names,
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
        state: RunState,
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
            require_vision_model(state.agent.model, resolved_provider_id(state.agent.model))
        except AppError as exc:
            # 模型吃不了图片 → 这一轮就不带图，工具结果的回灌不受影响。
            # 但这不该是**无声的**：用户会以为模型「看过图」，其实是整段被丢了。
            # 事件里只记原因与张数，不记路径（路径可能带用户数据）。
            logger.info(
                "workspace images skipped: vision unavailable",
                extra={"fields": {"model": state.agent.model, "count": len(artifact_ids)}},
            )
            state.recorder.event(
                "workspace.image.skipped",
                reason="vision_unavailable",
                count=len(artifact_ids),
                detail=exc.message,
            )
            # 让模型知道"有图但没送到"，否则它会以为工作区里没有图，进而声称核过版面。
            state.messages.append(
                {
                    "role": "user",
                    "content": (
                        f"（提示）工具产出了 {len(artifact_ids)} 张图片，但当前模型不支持图像输入，"
                        "所以没有附上。交付时不要声称核对过版面，如实说明「未做目视核对」。"
                    ),
                }
            )
            return
        images = collect_workspace_images(db, artifact_ids)
        if not images:
            return
        paths = "、".join(image.path for image in images)
        state.messages.append(
            {
                "role": "user",
                "content": (
                    f"工具在工作区产出了 {len(images)} 张图片（已附在本条消息里，"
                    f"最多回灌 {settings.workspace_image_max_count} 张）：{paths}。"
                    "看得到就据实核对版面；看不到就不要声称看过。"
                ),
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

    def _tool_log_sink(self, state: RunState, call: ToolCall) -> Callable[[ExecutorLogLine], None]:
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
        state: RunState,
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
        self._expose_artifact_tools(state)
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
    def _load_deferred(state: RunState, names: list[str]) -> list[str]:
        """把命中的工具从「引用」换成完整 spec，本轮后续请求即可调用。"""
        wanted = [name for name in names if name]
        if not wanted or not state.deferred_specs:
            return []
        by_name = {spec_name(spec): spec for spec in state.deferred_specs}
        loaded = [by_name[name] for name in wanted if name in by_name]
        if not loaded:
            return []
        loaded_names = {spec_name(spec) for spec in loaded}
        state.tool_specs[:] = [
            by_name.get(spec_name(spec), spec) if spec_name(spec) in loaded_names else spec
            for spec in state.tool_specs
        ]
        state.deferred_specs = [spec for spec in state.deferred_specs if spec_name(spec) not in loaded_names]
        state.tool_names = [spec_name(spec) for spec in state.tool_specs]
        return [spec_name(spec) for spec in loaded]

    async def _run_tool_search(self, state: RunState, call: ToolCall, iteration: int) -> ToolCallOutcome:
        query = str(call.arguments.get("query") or "")
        try:
            limit = int(call.arguments.get("limit") or settings.tool_search_top_k)
        except (TypeError, ValueError):
            limit = settings.tool_search_top_k
        limit = max(1, min(limit, 10))
        matches, matched = search_tools(state.deferred_specs, query, limit=limit)
        loaded = self._load_deferred(state, [spec_name(spec) for spec in matches])
        state.recorder.event(
            "tools.loaded",
            iteration=iteration,
            query=query[:200],
            matched=matched,
            loaded=len(loaded),
        )
        return ToolCallOutcome(
            invocation_id="",
            tool_name=TOOL_SEARCH_NAME,
            status=STATUS_SUCCEEDED,
            allowed=True,
            reason="",
            result={
                "matched": matched,
                "loaded": loaded,
                "tools": [spec.get("function") or {} for spec in matches],
            },
        )

    @staticmethod
    def _expose_artifact_tools(state: RunState) -> None:
        """把 artifact.read / artifact.list 加进本次运行的工具规格（已存在则不动）。

        必须**就地**追加：`RunContext` 拿的是 `state.tool_specs` 这个列表的引用，
        换成新列表等于把这些规格从本轮请求里删掉。
        """
        present = {(spec.get("function") or {}).get("name") for spec in state.tool_specs}
        for spec in artifact_tool_specs():
            name = spec["function"]["name"]
            if name in present:
                continue
            state.tool_specs.append(spec)
            state.tool_names.append(name)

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
