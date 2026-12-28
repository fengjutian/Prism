import logging
import time
from collections.abc import AsyncIterator
from contextvars import ContextVar
from typing import Any

from sqlalchemy.orm import Session

from app.core import runtime_config
from app.core.request_context import principal_var
from app.core.telemetry import record_run, span
from app.core.tenancy import current_tenant
from app.models.entities import (
    Agent,
    Conversation,
    Message,
    Run,
)
from app.services.agents.delivery.online_review import reviewer_for
from app.services.agents.models import semantic_cache
from app.services.agents.recovery.run_checkpoint import prepare_approval_resume
from app.services.agents.runtime import agent_harness
from app.services.agents.runtime.run_preparation import prepare_run
from app.services.agents.runtime.run_state import RunState
from app.services.agents.tools.run_tool_execution import attach_workspace_images, load_deferred, run_tool
from app.services.agents.tools.run_tools import apply_tool_search, tool_result_message
from app.services.conversations.chat_attachments import PreparedAttachment
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_gateway import (
    ModelProvider,
    get_model_provider,
)
from app.services.tooling.core.gateway import (
    ToolCallOutcome,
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


# TestClient copies this context into the request without affecting other runs.
run_provider_override: ContextVar[ModelProvider | None] = ContextVar("run_provider_override", default=None)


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
    principal = principal_var.get()
    scope = QuotaScope(
        key_id=key_id,
        user_id=principal.user_id if principal is not None else None,
        agent_id=agent_id,
        tenant_id=current_tenant(),
    )
    return Gateway(
        scope=scope,
        run_id=run_id,
        provider_override=provider if provider is not None else run_provider_override.get(),
        default_provider_factory=lambda: get_model_provider(),
        db=db,
    )


class AgentRuntime:
    """Agent Loop 的唯一编排点：拼上下文 → 调模型 → 治理工具 → 落库。

    provider 可注入，便于测试替换；默认按配置读取。
    """

    _apply_tool_search = staticmethod(apply_tool_search)
    _tool_result_message = staticmethod(tool_result_message)
    _load_deferred = staticmethod(load_deferred)
    _attach_workspace_images = staticmethod(attach_workspace_images)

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
        if reviewer_for(state.agent.id):
            return False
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
        attachments: tuple[PreparedAttachment, ...] = (),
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
                    attachments=attachments,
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
        attachments: tuple[PreparedAttachment, ...] = (),
        parent_run_id: str | None = None,
    ) -> tuple[Message, Message]:
        state = await prepare_run(
            db,
            conversation,
            user_content,
            build_gateway=self._build_gateway,
            mode=mode,
            image_urls=image_urls,
            attachments=attachments,
            parent_run_id=parent_run_id,
        )
        current.set_attribute("agent.id", state.agent.id)
        current.set_attribute("run.id", state.run_id)
        current.set_attribute("model", state.agent.model)
        # 与流式入口共用同一条循环：差别只在「怎么消费这条流」。
        return await agent_harness.HarnessRun(self, db, state).run()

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
        attachments: tuple[PreparedAttachment, ...] = (),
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
                    image_urls=image_urls,
                    attachments=attachments,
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
        attachments: tuple[PreparedAttachment, ...] = (),
    ) -> AsyncIterator[dict[str, Any]]:
        """逐事件产出，最后落库。

        与非流式入口跑的是**同一条循环**（`prism_harness.agent_loop`），
        这里只负责把事件翻译成 SSE 帧——事件编码集中在适配器一处。
        """
        state = await prepare_run(
            db,
            conversation,
            user_content,
            build_gateway=self._build_gateway,
            mode=mode,
            image_urls=image_urls,
            attachments=attachments,
        )
        current.set_attribute("agent.id", state.agent.id)
        current.set_attribute("run.id", state.run_id)
        current.set_attribute("model", state.agent.model)
        async for frame in agent_harness.HarnessRun(self, db, state).stream():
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
            run_tool=run_tool,
        )

        # 续跑与非流式对话共用同一条循环：只是起始轮次不同。
        return await agent_harness.HarnessRun(self, db, state).run()
