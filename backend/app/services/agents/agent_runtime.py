import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core import runtime_config
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.logging import log_event
from app.core.request_context import principal_key_id_var, run_id_var
from app.core.telemetry import record_run, span
from app.core.tenancy import current_tenant
from app.models.entities import (
    Agent,
    AgentRelease,
    ApiKey,
    Conversation,
    Message,
    Run,
    Team,
    ToolApproval,
    ToolInvocation,
    User,
    now_utc,
)
from app.services.agents import agent_releases, semantic_cache
from app.services.artifacts.workspace_image import collect_workspace_images, to_image_url
from app.services.conversations import conversation_history
from app.services.conversations.context import (
    _PER_MESSAGE_OVERHEAD,
    ChatMessage,
    ContextBreakdown,
    ContextResult,
    build_breakdown,
    build_messages,
    measure_tool_specs,
    tokens_for_parts,
    trim_to_budget,
)
from app.services.conversations.conversation_knowledge import build_knowledge_block
from app.services.conversations.conversation_modes import filter_tool_specs, mode_hint, normalize_mode
from app.services.conversations.summarizer import (
    SummaryOutcome,
    summarize_history,
    summarize_with_limits,
)
from app.services.conversations.todos import normalize_todos, todos_block
from app.services.conversations.word_export import requests_word, word_delivery_link
from app.services.execution.executor_client import ExecutorLogLine
from app.services.execution.run_stream import get_run_hub
from app.services.execution.runs import (
    STATUS_RUNNING,
    STATUS_WAITING_APPROVAL,
    RunRecorder,
    finalize_failure,
)
from app.services.governance import guardrails, sensitivity
from app.services.governance.approvals import STATUS_PENDING_APPROVAL, ApprovalRequired
from app.services.governance.policy import PolicyEngine
from app.services.identity.teams import context_block as team_context_block
from app.services.memory_store.memory import retrieve_block
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_connection import require_vision_model
from app.services.model_providers.model_gateway import (
    ModelProvider,
    ModelReply,
    ToolCall,
    get_model_provider,
)
from app.services.model_providers.registry import get_registry
from app.services.persona.loader import render_runtime_persona
from app.services.skills_catalog.skills import compose_system_prompt_parts
from app.services.tooling.tool_gateway import (
    STATUS_SUCCEEDED,
    ToolCallOutcome,
    ToolGateway,
)
from app.services.tooling.tool_offload import (
    ARTIFACT_TOOL_NAMES,
    artifact_tool_specs,
    build_envelope,
    offload_span,
    serialize_result,
    should_offload,
    with_artifact_tools,
)
from app.services.tooling.tool_registry import ToolRegistry
from app.services.tooling.tool_search import (
    TOOL_SEARCH_NAME,
    deferred_reference,
    spec_name,
    split_specs,
    tool_search_spec,
    total_chars,
)
from app.services.tooling.tool_search import (
    search as search_tools,
)
from app.services.usage_reporting.quota import QuotaScope, estimate_tokens, estimate_tokens_from_chars

logger = logging.getLogger(__name__)


def _title_from_first_message(content: str, *, limit: int = 60) -> str:
    """Build a compact deterministic title without spending another model call."""
    title = " ".join(content.split())
    if len(title) <= limit:
        return title
    return f"{title[: limit - 3].rstrip()}..."


def _user_display(db: Session) -> str:
    """当前用户的称呼（人设模板里要用）。

    取不到就返回通用称谓「用户」：人设是**叠加层**，
    不该因为「叫不出用户名」就让整轮对话失败。
    """
    key_id = principal_key_id_var.get()
    if not key_id:
        return "用户"
    api_key = db.get(ApiKey, key_id)
    if api_key is None or not getattr(api_key, "user_id", None):
        return "用户"
    user = db.get(User, api_key.user_id)
    if user is None:
        return "用户"
    return (user.display_name or "").strip() or "用户"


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


def resolved_provider_id(model: str) -> str | None:
    """这个逻辑模型会打到哪个上游（按路由规则）。

    视觉能力要按**实际上游**判断：能力标记允许按 "上游/模型" 配置，
    同一个逻辑 id 在两个上游上能力不同时，只有知道打到谁才判得准。
    """
    try:
        route = get_registry().route_for(model)
    except Exception:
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
    # 原始用户输入（可能已被 input guardrail 脱敏）。
    user_content: str = ""
    has_images: bool = False
    memory_chars: int = 0
    team_chars: int = 0
    config_hash: str = ""
    # 渐进式工具加载：只给了「名字 + 一句话」的那批工具的**完整** spec。
    # 空列表 = 没启用（或没超阈值），一次 tool_search 都不会发生。
    deferred_specs: list[dict[str, Any]] = field(default_factory=list)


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
        limit = runtime_config.get_setting("max_tokens_per_run")
        if limit <= 0:
            return False
        return self._budget_used_tokens(state) >= limit

    def _cache_eligible(self, db: Session, state: _RunState) -> bool:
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
        state = await self._start(
            db,
            conversation,
            user_content,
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
        state = await self._start(db, conversation, user_content, mode=mode, image_urls=image_urls)
        current.set_attribute("agent.id", state.agent.id)
        current.set_attribute("run.id", state.run_id)
        current.set_attribute("model", state.agent.model)
        from app.services.agents.agent_harness import HarnessRun

        async for frame in HarnessRun(self, db, state).stream():
            yield frame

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
        parent_run_id: str | None = None,
    ) -> _RunState:
        # 输入审核发生在落库与建 Run 之前：被拦下的请求不该留下一条用户消息。
        # 脱敏则改写 content，后续历史里保留的是脱敏版本。
        guard = guardrails.check(db, user_content, "input")
        if guard.blocked:
            # 拦截发生在建 Run 之前；命中事件要单独提交，否则异常处理回滚会把它一起丢掉。
            db.commit()
            raise AppError(
                ErrorCode.GUARDRAIL_BLOCKED,
                "输入被内容审核拦截",
                status_code=400,
                details={"rules": sorted({hit.rule for hit in guard.hits})},
            )
        user_content = guard.text
        agent = db.get(Agent, conversation.agent_id)
        if agent is None:
            raise AppError(ErrorCode.NOT_FOUND, "Agent not found", status_code=404)
        # 发布 / 灰度：这一轮跑哪一版由发布决定，不由「Agent 表当前值」决定。
        # 同一个 conversation_id always 落在同一条发布上（见 agent_releases.bucket_of）。
        release = agent_releases.resolve_release(db, agent.id, conversation.id)
        effective = agent_releases.effective_agent(agent, release)
        # 会话级模型覆盖优先于发布快照：用户在输入框里选了模型，就是对这一次会话的
        # 明确承诺。`EffectiveAgent` 是 frozen 的，所以用 replace 生成新快照。
        if conversation.model:
            effective = replace(effective, model=conversation.model)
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

        run = Run(
            id=run_id,
            status=STATUS_RUNNING,
            started_at=now_utc(),
            knowledge_filters=dict(conversation.knowledge_filters or {}),
            parent_run_id=parent_run_id,
            **fallback,
        )
        db.add(run)
        db.flush()

        recorder = RunRecorder(db, run)
        # 单次请求可临时覆盖；否则用会话上的粘性设置；再否则回落默认值。
        resolved_mode = normalize_mode(mode or conversation.mode, default=settings.default_conversation_mode)

        system_prompt, applied_skills, skills_chars = compose_system_prompt_parts(db, effective)
        # 人设叠加层（可在运行时切换）。
        #
        # **不改写 `Agent.system_prompt` 字段本身**——那是用户手写的提示词，
        # 人设是叠加在它上面的一层。切换人设只改 `agents.persona_code`，
        # 之后的消息走新人设，之前的历史不动。
        #
        # 人设取 **Agent 当前值**而不是发布快照：它是运行时覆盖层，
        # 不是被发布钉住的配置（与 `secret_names` 同一口径）。
        # 没有设人设的 Agent 走原路径，system prompt 逐字节不变。
        persona_code = getattr(agent, "persona_code", None)
        if persona_code:
            persona_block = render_runtime_persona(
                persona_code,
                agent_name=agent.name,
                user_display=_user_display(db),
            )
            if persona_block:
                system_prompt = f"{persona_block}\n\n{system_prompt}".strip()
        hint = mode_hint(resolved_mode)
        if hint:
            system_prompt = f"{system_prompt}\n\n{hint}".strip()
        if requests_word(user_content):
            system_prompt += (
                "\n\n本轮由平台将最终回复转换为可下载的 Word 文档。"
                "请直接在最终回复中用 Markdown 写出完整正文，"
                "无需调用文件生成或发送工具，也无需提供生成脚本或自拟下载链接。"
            )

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
        memory_level = None
        if settings.memory_enabled:
            memory_block = retrieve_block(
                db,
                user_content,
                agent_id=agent.id,
                limit=runtime_config.get_setting("memory_inject_limit"),
            )
            memory_level = memory_block.sensitivity
            if memory_block.text:
                system_prompt = f"{system_prompt}\n\n{memory_block.text}".strip()
                memory_chars = len(memory_block.text)
                log_event(
                    logger,
                    "memory injected",
                    conversation_id=conversation.id,
                    memory_chars=len(memory_block.text),
                )

        # 会话级待办：工具结果会被裁剪，计划本身必须每轮重新注入，
        # 否则长任务做到一半就会「忘了自己做到哪」。
        todos_chars = 0
        todo_block = todos_block(normalize_todos(conversation.todos))
        if todo_block:
            system_prompt = f"{system_prompt}\n\n{todo_block}".strip()
            todos_chars = len(todo_block)

        # 合并会话挂库与 Agent 默认库，注入本轮目录和可引用的检索结果。
        knowledge_chars = 0
        knowledge = build_knowledge_block(
            db,
            knowledge_base_ids=list(conversation.knowledge_base_ids or []),
            agent_id=agent.id,
            query=user_content,
            default_knowledge_base_ids=agent.default_knowledge_base_ids,
            filters=run.knowledge_filters,
        )
        filter_hint = "本轮知识库检索受用户设置的文档筛选条件限制。" if run.knowledge_filters else ""
        knowledge_prompt = "\n\n".join(part for part in (knowledge.directory, filter_hint, knowledge.text) if part)
        if knowledge_prompt:
            system_prompt = f"{system_prompt}\n\n{knowledge_prompt}".strip()
            knowledge_chars = len(knowledge_prompt)
            log_event(
                logger,
                "knowledge injected",
                conversation_id=conversation.id,
                knowledge_bases=knowledge.bases_used,
                knowledge_hits=knowledge.hits,
            )
        if knowledge.rerank_fallback:
            # 检索成功、排名退回初始顺序：结果照用，但「这轮排名是降级的」必须留痕，
            # 否则聊天路径上完全看不出检索质量掉了一档。
            log_event(
                logger,
                "knowledge rerank fallback",
                conversation_id=conversation.id,
                knowledge_hits=knowledge.hits,
            )
            recorder.event("knowledge.rerank.fallback", hits=knowledge.hits)

        # ---- 数据分级（V0.5）----
        # 本次运行的级别 = 会话已累积级别 与 本轮注入的知识片段级别 的较严者。
        # 会话**只升不降**：一旦碰过 L3，后续轮次也不能再发给只允许 L2 的供应商。
        # 级别随后被外发检查（services/governance/data_egress.py）读取，
        # 所以必须在任何模型调用之前设置。
        run_level = sensitivity.max_level(conversation.sensitivity, knowledge.sensitivity, memory_level)
        sensitivity.ensure_agent_cap(agent.sensitivity_cap, run_level)
        if sensitivity.rank(run_level) > sensitivity.rank(conversation.sensitivity or sensitivity.LOWEST):
            conversation.sensitivity = run_level
        sensitivity.set_run_level(run_level)

        # system 提示词的构成——占用分解要能回答「空间被谁吃了」
        context_parts: dict[str, int] = {
            "agent": len(effective.system_prompt or ""),
            "skills": skills_chars,
            "mode": len(hint) if hint else 0,
            "memory": memory_chars,
            # 会话级待办清单（write_todos）
            "todos": todos_chars,
            # 会话绑定的知识库片段
            "knowledge": knowledge_chars,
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
            select(Message).where(Message.conversation_id == conversation.id).order_by(Message.created_at.asc())
        ).all()
        history = [
            ChatMessage(role=m.role, content=m.content) for m in history_rows if m.role in {"user", "assistant"}
        ]
        if conversation.title == "New conversation":
            first_prompt = next((m.content for m in history if m.role == "user" and m.content.strip()), "")
            if title := _title_from_first_message(first_prompt):
                db.execute(
                    update(Conversation)
                    .where(Conversation.id == conversation.id, Conversation.title == "New conversation")
                    .values(title=title)
                )

        summary = await self._ensure_summary(db, conversation, agent, history, system_prompt, run_id=run_id)
        context_parts["summary"] = len(summary) if summary else 0
        context = build_messages(
            system_prompt, history, runtime_config.get_setting("context_max_chars"), summary=summary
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
                max_chars=runtime_config.get_setting("context_max_chars"),
            )
            recorder.event(
                "context.trimmed",
                stage="history_load",
                history_messages=len(history),
                dropped_messages=context.dropped_messages,
                truncated_newest=context.truncated_newest,
                used_chars=context.used_chars,
                max_chars=runtime_config.get_setting("context_max_chars"),
            )

        # 只把「策略已放行」的工具暴露给模型：模型连看不到的工具都不会去请求。
        # ask / plan 模式再收窄到只读工具，被裁掉的工具对模型而言不存在。
        all_specs = self._available_tool_specs(db, agent=agent)
        tool_specs = filter_tool_specs(
            all_specs,
            mode=resolved_mode,
            read_only_names=self._read_only_tool_names(db, agent_id=agent.id),
        )
        tool_names = [spec["function"]["name"] for spec in tool_specs]
        # 之前有旁路结果时，把 artifact.read / artifact.list 一起暴露给模型，
        # 这样它能在新一轮对话里把细节读回来（或先找回 invocation_id）。
        if self._conversation_has_offloaded(db, conversation_id=conversation.id):
            tool_specs = with_artifact_tools(tool_specs)
            tool_names = [spec["function"]["name"] for spec in tool_specs]
        messages: list[dict[str, Any]] = [{"role": m.role, "content": m.content} for m in context.messages]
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

        # 渐进式工具加载：超阈值才把长尾工具降级成「名字 + 一句话」。
        tool_specs, tool_names, deferred_specs = self._apply_tool_search(
            specs=tool_specs, bound_names=set(agent.tool_names or [])
        )

        run.knowledge_citations = list(knowledge.citations)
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
            deferred_specs=deferred_specs,
            messages=messages,
            context_parts=context_parts,
            user_content=user_content,
            has_images=bool(image_urls),
            memory_chars=memory_chars,
            team_chars=team_chars,
            config_hash=semantic_cache.config_fingerprint(effective.model, system_prompt),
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

        token 侧（`CONTEXT_TOKEN_BREAKDOWN_ENABLED`，默认关）：把同一份占用
        换算成 token 估算值。system 内部的 5 项（agent / skills / mode /
        memory / summary）由 `tokens_for_parts` 从字符分项折算——与消息侧
        同一个系数（3.2 字符/token），所以两边对得上。
        """
        token_enabled = settings.context_token_breakdown_enabled
        budget_chars = runtime_config.get_setting("context_max_chars")
        return build_breakdown(
            budget_chars=budget_chars,
            messages=state.messages,
            parts=state.context_parts,
            tool_spec_chars=measure_tool_specs(state.tool_specs),
            dropped_messages=state.context.dropped_messages,
            truncated_newest=state.context.truncated_newest,
            budget_tokens=(estimate_tokens_from_chars(budget_chars) if token_enabled else 0),
            parts_tokens=tokens_for_parts(state.context_parts) if token_enabled else None,
            token_breakdown_enabled=token_enabled,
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
        outcome = trim_to_budget(state.messages, budget_chars=runtime_config.get_setting("context_max_chars"))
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
            max_chars=runtime_config.get_setting("context_max_chars"),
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
            max_chars=runtime_config.get_setting("context_max_chars"),
        )
        if outcome.still_over_budget:
            log_event(
                logger,
                "context still over budget after trimming",
                level=logging.WARNING,
                run_id=state.run_id,
                used_chars=outcome.used_chars,
                max_chars=runtime_config.get_setting("context_max_chars"),
            )

    def _pause_for_approval(self, db: Session, state: _RunState, exc: ApprovalRequired) -> None:
        """保存现场：检查点进数据库，进程重启后审批依然有效。"""
        state.run.status = STATUS_WAITING_APPROVAL
        state.run.checkpoint = [
            {key: value for key, value in message.items() if key != "image_urls"} for message in state.messages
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
            self._available_tool_specs(db, agent=agent),
            mode=mode,
            read_only_names=self._read_only_tool_names(db, agent_id=agent.id),
        )
        # 续跑时同样要把 artifact.read / artifact.list 补回来：检查点里可能有被旁路的结果
        if self._conversation_has_offloaded(db, conversation_id=conversation.id):
            tool_specs = with_artifact_tools(tool_specs)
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
        release = db.get(AgentRelease, run.release_id) if run.release_id else None
        effective = agent_releases.effective_agent(agent, release)

        tool_specs, tool_names, deferred_specs = self._apply_tool_search(
            specs=tool_specs, bound_names=set(agent.tool_names or [])
        )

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
        # 续跑发生在一个新的请求/任务里：上下文变量不会跟着审批请求带过来。
        # 不在这里恢复，一次 L3 运行在审批通过后就会被当成 L1 放行出去。
        conversation = db.get(Conversation, run.conversation_id) if run.conversation_id else None
        if conversation is not None:
            sensitivity.set_run_level(conversation.sensitivity)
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

        # 续跑与非流式对话共用同一条循环：只是起始轮次不同。
        from app.services.agents.agent_harness import HarnessRun

        return await HarnessRun(self, db, state).run()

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

        keep = max(0, runtime_config.get_setting("context_summary_keep_messages"))
        already = conversation.summary_message_count or 0
        pending_end = len(history) - keep
        # 还没攒够一批就不摘要：否则每轮都要多调一次模型，得不偿失
        if pending_end - already < max(1, keep):
            return conversation.summary

        total = sum(len(message.content) + _PER_MESSAGE_OVERHEAD for message in history)
        budget = runtime_config.get_setting("context_max_chars")
        trigger_ratio = runtime_config.get_setting("context_summary_trigger_ratio")
        if total + len(system_prompt) <= budget * trigger_ratio:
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
        # Context summarization also waits on a model before the first harness turn.
        db.commit()
        try:
            if settings.context_summary_limits_enabled:
                outcome = await summarize_with_limits(
                    gateway,
                    model=agent.model,
                    messages=history[already:pending_end],
                    previous_summary=conversation.summary,
                    max_chars=settings.context_summary_max_chars,
                    primary_tokens=settings.context_summary_input_token_limit,
                    retry_tokens=settings.context_summary_input_retry_token_limit,
                )
            else:
                outcome = SummaryOutcome(
                    text=await summarize_history(
                        gateway,
                        model=agent.model,
                        messages=history[already:pending_end],
                        previous_summary=conversation.summary,
                        max_chars=settings.context_summary_max_chars,
                    )
                )
        except Exception:
            logger.warning(
                "summarize failed, falling back to truncation",
                exc_info=True,
                extra={"fields": {"conversation_id": conversation.id}},
            )
            return conversation.summary

        conversation.summary = outcome.text
        if outcome.degraded == "placeholder":
            # 占位摘要也要往前推进覆盖范围：否则下一轮会拿同一段超长历史再试一次，
            # 变成「每轮都失败一次模型调用」。
            keep = max(0, settings.context_summary_placeholder_keep_messages)
            conversation.summary_message_count = max(already, len(history) - keep)
        else:
            conversation.summary_message_count = pending_end
        db.flush()
        log_event(
            logger,
            "history summarized",
            conversation_id=conversation.id,
            summarized_messages=pending_end - already,
            summary_chars=len(outcome.text),
            degraded=outcome.degraded or "",
        )
        return conversation.summary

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

    def _tool_log_sink(self, state: _RunState, call: ToolCall) -> Callable[[ExecutorLogLine], None]:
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
    def _apply_tool_search(
        *,
        specs: list[dict[str, Any]],
        bound_names: set[str],
    ) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
        """按阈值决定是否把长尾工具降级成引用。

        返回 ``(给模型的 specs, 工具名, deferred 的完整 specs)``；
        不启用 / 没超阈值时原样返回（``deferred`` 为空）。
        """
        names = [spec_name(spec) for spec in specs]
        if not settings.tool_search_enabled:
            return specs, names, []
        core, deferred = split_specs(
            specs,
            bound_names=bound_names,
            min_tools=settings.tool_search_min_tools,
            min_chars=settings.tool_search_min_chars,
        )
        if not deferred:
            return core, [spec_name(spec) for spec in core], []
        head = [*core, tool_search_spec(settings.tool_search_top_k)]
        head.extend(deferred_reference(spec) for spec in deferred)
        log_event(
            logger,
            "tools deferred",
            core_tools=len(core),
            deferred_tools=len(deferred),
            chars_before=total_chars(specs),
            chars_after=total_chars(head),
        )
        return head, [spec_name(spec) for spec in head], deferred

    @staticmethod
    def _load_deferred(state: _RunState, names: list[str]) -> list[str]:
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

    async def _run_tool_search(self, state: _RunState, call: ToolCall, iteration: int) -> ToolCallOutcome:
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
    def _expose_artifact_tools(state: _RunState) -> None:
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
            if tool.read_only and engine.evaluate_tool(agent_id=agent_id, tool=tool).allowed
        }

    @staticmethod
    def _available_tool_specs(db: Session, *, agent: Agent) -> list[dict[str, Any]]:
        """这个 Agent 能看到的工具。

        两道闸：

        1. **策略**（`PolicyEngine`）——能不能调，是治理问题；
        2. **绑定**（`agents.tool_names`）——用哪些工具，是配置问题。

        ⚠️ `tool_names` 为空 = **不额外限制**（不是「一个工具都不能用」）。
        绝大多数老 Agent 没绑过任何工具，但它们照常能用全部已启用工具；
        把空列表解释成「全禁」等于给老 Agent 加一列就把它们全打瞎了。
        """
        engine = PolicyEngine(db)
        bound = set(agent.tool_names or [])
        specs: list[dict[str, Any]] = []
        for tool in ToolRegistry(db).list_enabled():
            if tool.name in ARTIFACT_TOOL_NAMES:
                # 平台能力，不跟着注册表一起暴露：
                # 只有真的存在旁路结果时才让模型看见它们（见 _expose_artifact_tools）
                continue
            if bound and tool.name not in bound:
                # 这个 Agent 没绑这个工具 → 模型连看都看不到它。
                continue
            if not engine.evaluate_tool(agent_id=agent.id, tool=tool).allowed:
                continue
            specs.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description or tool.name,
                        "parameters": tool.input_schema or {"type": "object", "additionalProperties": False},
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
