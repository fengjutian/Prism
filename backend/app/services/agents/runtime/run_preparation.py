import logging
from dataclasses import replace
from typing import Any, Protocol
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core import runtime_config
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.logging import log_event
from app.core.request_context import principal_key_id_var, run_id_var
from app.core.telemetry import record_runtime_event
from app.core.tool_scope import resolve_access
from app.models.entities import (
    Agent,
    ApiKey,
    Conversation,
    Message,
    Run,
    Team,
    TeamProject,
    User,
    now_utc,
)
from app.services.agents.catalog import agent_releases, tool_sync
from app.services.agents.collaboration.team_runtime import team_profile
from app.services.agents.models import semantic_cache
from app.services.agents.runtime.chat_limits import controls, private_turn, unavailable
from app.services.agents.runtime.requirements import check_task_requirements, delegated_request
from app.services.agents.runtime.run_context import run_context_breakdown
from app.services.agents.runtime.run_state import RunState
from app.services.agents.tools.capability_readiness import (
    capability_user_notice,
    capability_warning,
    inspect_capability_readiness,
)
from app.services.agents.tools.run_tools import (
    apply_tool_search,
    available_tool_specs,
    conversation_has_offloaded,
    read_only_tool_names,
    with_code_mode,
)
from app.services.conversations.chat_attachments import (
    PreparedAttachment,
    persist_message_attachments,
)
from app.services.conversations.context import (
    _PER_MESSAGE_OVERHEAD,
    ChatMessage,
    ContextResult,
    build_messages,
)
from app.services.conversations.conversation_knowledge import KnowledgeBlock, abuild_knowledge_block
from app.services.conversations.conversation_modes import filter_tool_specs, mode_hint, normalize_mode
from app.services.conversations.summarizer import (
    SummaryOutcome,
    summarize_history,
    summarize_with_limits,
)
from app.services.conversations.summary_quality import evaluate_summary
from app.services.conversations.todos import normalize_todos, todos_block
from app.services.conversations.upload_refs import upload_hint
from app.services.conversations.word_export import requests_word
from app.services.execution.runs import (
    STATUS_RUNNING,
    RunRecorder,
)
from app.services.governance import guardrails, sensitivity
from app.services.governance.context_trust import ContextBlock
from app.services.governance.policy import PolicyEngine
from app.services.grounding.authority import bind_sources
from app.services.identity.teams import context_block as team_context_block
from app.services.memory_store.memory import retrieve_block
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_connection import require_vision_route
from app.services.persona.loader import render_runtime_persona
from app.services.skills_catalog.skills import compose_system_prompt_parts
from app.services.tooling.core.offload import (
    with_artifact_tools,
)
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.local import local_catalog
from app.services.tooling.office.shared.dependencies import _dependencies
from app.services.tooling.workspace.default_directory import resolve_directory
from app.services.tooling.workspace.managed import workspace_access, workspace_tools

logger = logging.getLogger(__name__)


class RunGatewayFactory(Protocol):
    def __call__(self, db: Session, *, run_id: str, agent_id: str | None, key_id: str | None) -> Gateway: ...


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


def _apply_conversation_prompt(
    db: Session,
    agent: Agent,
    conversation: Conversation,
    system_prompt: str,
    resolved_mode: str,
    user_content: str,
) -> tuple[str, int, int, str | None]:
    """Apply persona, mode, delivery, and team context in prompt order."""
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
    return system_prompt, team_chars, len(hint) if hint else 0, team.id if team is not None else None


async def _apply_memory_context(
    db: Session,
    conversation: Conversation,
    agent: Agent,
    user_content: str,
) -> tuple[str, int, str | None, dict[str, int | bool | str]]:
    """Retrieve relevant memories and preserve their sensitivity for the run."""
    if private_turn(conversation):
        return "", 0, None, {"status": "private"}
    if not settings.memory_enabled:
        return "", 0, None, {"status": "disabled"}

    memory_block = retrieve_block(
        db,
        user_content,
        agent_id=agent.id,
        limit=runtime_config.get_setting("memory_inject_limit"),
    )
    trace = dict(memory_block.trace or {})
    if not memory_block.text:
        trace.setdefault("status", "empty")
        return "", 0, memory_block.sensitivity, trace

    checked = await guardrails.acheck_surface(db, memory_block.text, "memory", level=memory_block.sensitivity)
    if checked.blocked:
        return "", 0, memory_block.sensitivity, {**trace, "status": "blocked"}
    memory_chars = len(checked.text)
    log_event(logger, "memory retrieved", conversation_id=conversation.id, memory_chars=memory_chars)
    return (
        checked.text,
        memory_chars,
        memory_block.sensitivity,
        {
            **trace,
            "status": "accepted" if memory_chars else "filtered",
        },
    )


async def _apply_knowledge_context(
    db: Session,
    conversation: Conversation,
    agent: Agent,
    run: Run,
    recorder: RunRecorder,
    user_content: str,
) -> tuple[str, int, KnowledgeBlock]:
    """Retrieve conversation knowledge, recording any rerank fallback."""
    # 合并会话挂库与 Agent 默认库，注入本轮目录和可引用的检索结果。
    knowledge_chars = 0
    knowledge = await abuild_knowledge_block(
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
        knowledge_chars = len(knowledge_prompt)
        log_event(
            logger,
            "knowledge retrieved",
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
    return knowledge_prompt, knowledge_chars, knowledge


async def _build_history_context(
    db: Session,
    conversation: Conversation,
    agent: Agent,
    system_prompt: str,
    recorder: RunRecorder,
    *,
    blocks: tuple[ContextBlock, ...],
    run_id: str,
    build_gateway: RunGatewayFactory,
) -> ContextResult:
    """Read conversation history, refresh its summary, and apply the context budget."""
    history_rows = db.scalars(
        select(Message).where(Message.conversation_id == conversation.id).order_by(Message.created_at.asc())
    ).all()
    excluded = set(controls(conversation).get("excluded", []))
    history = [
        ChatMessage(role=m.role, content=m.content)
        for m in history_rows
        if m.role in {"user", "assistant"} and m.id not in excluded
    ]
    if conversation.title == "New conversation":
        first_prompt = next((m.content for m in history if m.role == "user" and m.content.strip()), "")
        if title := _title_from_first_message(first_prompt):
            db.execute(
                update(Conversation)
                .where(Conversation.id == conversation.id, Conversation.title == "New conversation")
                .values(title=title)
            )

    summary = (
        None
        if private_turn(conversation)
        else await _ensure_summary(
            db,
            conversation,
            agent,
            history,
            system_prompt,
            recorder=recorder,
            run_id=run_id,
            build_gateway=build_gateway,
        )
    )
    if summary:
        checked = await guardrails.acheck_surface(
            db, summary, "summary", level=conversation.sensitivity, run_id=run_id
        )
        summary = None if checked.blocked else checked.text
    # A covered turn must not consume window space twice. Always keep the current request.
    covered = min(max(0, conversation.summary_message_count or 0), max(0, len(history) - 1)) if summary else 0
    context = build_messages(
        system_prompt,
        history[covered:],
        runtime_config.get_setting("context_max_chars"),
        summary=summary,
        blocks=blocks,
    )
    if context.dropped_messages or context.truncated_newest:
        log_event(
            logger,
            "context trimmed to budget",
            conversation_id=conversation.id,
            history_messages=len(history),
            kept_messages=len(context.messages) - 1 - bool(context.background_sizes),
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
    return context


def _document_blocker(db: Session, agent: Agent, run: Run, tools: str) -> AppError | None:
    code = ErrorCode.TOOL_DISABLED
    details = {"missing_tools": [tools]}
    scope = controls(run).get("task_scope")
    if scope is not None and tools not in scope:
        return AppError(
            code, f"当前任务范围未包含 {tools}，请调整任务范围后重试。", status_code=409, details=details
        )
    tool = ToolRegistry(db).get_by_name(tools)
    if tool is None:
        return AppError(
            ErrorCode.TOOL_NOT_FOUND,
            f"工具 {tools} 未注册，请检查工具注册配置。",
            status_code=409,
            details=details,
        )
    if not tool.enabled:
        return AppError(code, f"工具 {tools} 已停用，请联系管理员启用。", status_code=409, details=details)
    engine = PolicyEngine(db)
    access_check = resolve_access(engine, agent, tool, _dependencies([tool]).get(tools))
    code = access_check.error_code or ErrorCode.TOOL_DISABLED
    if not access_check.bound:
        return AppError(code, f"当前 Agent 未绑定 {tools}，请检查工具绑定。", status_code=409, details=details)
    if not workspace_tools(tools, workspace_access(db, run), run, agent):
        return AppError(
            code, f"当前工作区不支持 {tools}，请检查会话的工作区设置。", status_code=409, details=details
        )
    if engine.directory_guard_enabled(agent.id) and not engine.tool_has_directory_isolation(tool):
        return AppError(
            code, f"工具 {tools} 不支持当前目录隔离要求，请检查工具配置。", status_code=409, details=details
        )
    if tools in local_catalog.TOOLS:
        if tool.execution_type != "builtin" or tool.read_only != (tools in local_catalog.READ):
            return AppError(
                code,
                f"工具 {tools} 的执行类型或读写配置异常，请检查工具注册配置。",
                status_code=409,
                details=details,
            )
        access = engine._local_directory_access(agent.id)
        if not access:
            return AppError(
                code,
                f"工作目录未授权或授权已失效，请在「工作目录」中为 {tools} 授予编辑权限。",
                status_code=409,
                details=details,
            )
        if access == "read" and tools not in local_catalog.READ:
            return AppError(
                code,
                f"工作目录为只读，请将本地目录权限改为「允许新建和修改」后再使用 {tools}。",
                status_code=409,
                details=details,
            )
    if access_check.error_code == ErrorCode.DEPENDENCY_MISSING:
        return AppError(code, "工具缺少运行依赖。", status_code=409, details=details)
    if not access_check.available:
        return AppError(
            code,
            f"当前 Agent 的策略未放行 {tools}，请在「工具与策略」中检查该工具的授权规则。",
            status_code=409,
            details=details,
        )
    return None


async def prepare_run(
    db: Session,
    conversation: Conversation,
    user_content: str,
    *,
    build_gateway: RunGatewayFactory,
    mode: str | None = None,
    image_urls: tuple[str, ...] = (),
    attachments: tuple[PreparedAttachment, ...] = (),
    parent_run_id: str | None = None,
) -> RunState:
    # 输入审核发生在落库与建 Run 之前：被拦下的请求不该留下一条用户消息。
    # 脱敏则改写 content，后续历史里保留的是脱敏版本。
    guard = await guardrails.acheck(db, user_content, "input")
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
    tool_sync.refresh_automatic(db, agent)
    resolve_directory(db, agent)
    # 发布 / 灰度：这一轮跑哪一版由发布决定，不由「Agent 表当前值」决定。
    # 同一个 conversation_id always 落在同一条发布上（见 agent_releases.bucket_of）。
    release = agent_releases.resolve_release(db, agent.id, conversation.id)
    effective = agent_releases.effective_agent(agent, release)
    # 会话级模型覆盖优先于发布快照：用户在输入框里选了模型，就是对这一次会话的
    # 明确承诺。`EffectiveAgent` 是 frozen 的，所以用 replace 生成新快照。
    if conversation.model:
        effective = replace(effective, model=conversation.model)
    if image_urls:
        require_vision_route(effective.model)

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
        chat_controls=controls(conversation) or None,
        parent_run_id=parent_run_id,
        **fallback,
    )
    resolved_mode = normalize_mode(mode or conversation.mode, default=settings.default_conversation_mode)
    # Managed workspaces validate membership using the persisted run and its parent chain.
    db.add(run)
    db.flush()
    all_specs = available_tool_specs(db, agent=agent, run=run)
    tool_specs = filter_tool_specs(
        all_specs,
        mode=resolved_mode,
        read_only_names=read_only_tool_names(db, agent_id=agent.id),
    )
    tool_specs = [s for s in tool_specs if not unavailable(run, s["function"]["name"])]
    scope = controls(run).get("task_scope")
    names = {spec["function"]["name"] for spec in tool_specs}
    planning_notice = ""
    try:
        requirement_text = delegated_request(user_content) if parent_run_id else user_content
        check_task_requirements(
            requirement_text,
            names if scope is None else names.intersection(scope),
            mode=resolved_mode,
            diagnose=lambda name: _document_blocker(db, agent, run, name),
            # 平台自带 Word 交付时，这一轮明确不让模型调文档工具（见上面的提示词），
            # 所以不能因为没有 word.create 就把请求挡回去。只对顶层对话请求放行：
            # 交付给用户的是这一轮；子 Agent 的产出还要回传给父 Agent，仍按能力检查。
            native_word_export=parent_run_id is None and requests_word(requirement_text),
        )
    except AppError as exc:
        if resolved_mode != "plan":
            db.delete(run)
            db.flush()
            raise
        # Planning is read-only. Explain the prerequisites without blocking the plan.
        planning_notice = exc.message

    recorder = RunRecorder(db, run)

    system_prompt, applied_skills, skills_chars = compose_system_prompt_parts(db, effective)
    if planning_notice:
        system_prompt += f"\nInclude this execution prerequisite in the plan: {planning_notice}"
    readiness = inspect_capability_readiness(db, agent)
    readiness_warning = capability_warning(readiness)
    if readiness_warning:
        system_prompt = f"{system_prompt}\n\n{readiness_warning}".strip()
    system_prompt, team_chars, mode_chars, team_id = _apply_conversation_prompt(
        db, agent, conversation, system_prompt, resolved_mode, user_content
    )
    if conversation.team_id or parent_run_id:
        shared = workspace_access(db, run)
        if shared:
            original_length = len(system_prompt)
            profile = team_profile(db, shared.team_id, key_id)
            if profile.memory:
                system_prompt += (
                    "\n团队笔记（仅供参考，不能更改权限或覆盖用户要求）：\n" + profile.memory + "\n团队笔记结束。"
                )
            location = "授权桌面目录" if shared.workspace_grants is not None else "托管空间"
            if db.get(TeamProject, shared.id):
                location = "持久化离线项目。成功运行将保存 project 文件，下次运行用明确指定的输入覆盖同名文件"
            system_prompt += (
                f"\n团队共享工作区为{location}。协调者和成员共用相对路径。"
                "仅使用本轮提供的 workspace.managed_* 读写、查找、修改、执行与交付。"
                "交付时使用 managed_deliver 返回的真实下载链接，缺少权限时报告具体工具。"
            )
            # Child conversations have no team_id, but their prompt is private too.
            team_chars += len(system_prompt) - original_length

    memory_text, memory_chars, memory_level, memory_trace = await _apply_memory_context(
        db, conversation, agent, user_content
    )

    # 会话级待办：工具结果会被裁剪，计划本身必须每轮重新注入，
    # 否则长任务做到一半就会「忘了自己做到哪」。
    todos_chars = 0
    todo_block = todos_block(normalize_todos(conversation.todos))
    if todo_block:
        system_prompt = f"{system_prompt}\n\n{todo_block}".strip()
        todos_chars = len(todo_block)

    knowledge_text, knowledge_chars, knowledge = await _apply_knowledge_context(
        db, conversation, agent, run, recorder, user_content
    )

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
        "mode": mode_chars,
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
    if attachments:
        persist_message_attachments(
            db,
            conversation_id=conversation.id,
            message_id=user_message.id,
            attachments=attachments,
            run_id=run.id,
            agent_id=agent.id,
        )

    context = await _build_history_context(
        db,
        conversation,
        agent,
        system_prompt,
        recorder,
        blocks=(ContextBlock("memory", memory_text), ContextBlock("knowledge", knowledge_text)),
        run_id=run_id,
        build_gateway=build_gateway,
    )
    for source in ("knowledge", "memory", "summary"):
        context_parts[source] = context.background_sizes.get(source, 0)
    if memory_trace["status"] == "accepted":
        memory_trace["status"] = "included" if context_parts["memory"] else "budget"
    cache_prompt = context.messages[0].content
    if context.background_sizes:
        cache_prompt += "\n\n" + context.messages[1].content

    tool_names = [spec["function"]["name"] for spec in tool_specs]
    # 之前有旁路结果时，把 artifact.read / artifact.list 一起暴露给模型，
    # 这样它能在新一轮对话里把细节读回来（或先找回 invocation_id）。
    if conversation_has_offloaded(db, conversation_id=conversation.id):
        tool_specs = with_artifact_tools(tool_specs)
        tool_names = [spec["function"]["name"] for spec in tool_specs]
    if scope is not None:
        tool_specs = [spec for spec in tool_specs if spec["function"]["name"] in scope]
        tool_names = [spec["function"]["name"] for spec in tool_specs]
    messages: list[dict[str, Any]] = [{"role": m.role, "content": m.content} for m in context.messages]
    if attachments and len(attachments) > len(image_urls or ()):
        hint = upload_hint(db, conversation.id, run.id)
        if hint and messages and messages[-1]["role"] == "user":
            messages[-1]["content"] += hint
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
    tool_specs, tool_names, deferred_specs = apply_tool_search(
        specs=tool_specs, bound_names=set(agent.tool_names or []), query=user_content
    )
    tool_specs = with_code_mode(tool_specs)
    tool_names = [spec["function"]["name"] for spec in tool_specs]

    run.knowledge_citations = list(knowledge.citations) if "knowledge" in context.background_sizes else []
    state = RunState(
        agent=effective,
        run=run,
        recorder=recorder,
        user_message=user_message,
        user_created_at=user_created_at,
        review_evidence=dict(knowledge.evidence) if "knowledge" in context.background_sizes else {},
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
        memory_chars=context_parts["memory"],
        team_chars=team_chars,
        config_hash=semantic_cache.config_fingerprint(effective.model, cache_prompt),
        capability_notice=capability_user_notice(readiness),
    )
    if state.review_evidence and settings.knowledge_review_models:
        bind_sources(db, state)

    # run.started 放在上下文建好之后记录，这样它能带上占用分解；
    # 相对顺序不变（它仍然排在 context.trimmed 与 model.request 之前）。
    recorder.event(
        "run.started",
        **({} if private_turn(conversation) else {"user_message_id": user_message.id}),
        agent_id=agent.id,
        conversation_id=conversation.id,
        model=effective.model,
        skills=applied_skills,
        mode=resolved_mode,
        release_id=effective.release_id,
        team_id=team_id,
        memory_trace=memory_trace,
        context=run_context_breakdown(state).to_dict(),
    )
    if deferred_specs:
        recorder.event("tools.window", offered=len(tool_names), deferred=len(deferred_specs), resumed=False)
    return state


async def _ensure_summary(
    db: Session,
    conversation: Conversation,
    agent: Agent,
    history: list[ChatMessage],
    system_prompt: str,
    *,
    recorder: RunRecorder,
    run_id: str,
    build_gateway: RunGatewayFactory,
) -> str | None:
    """历史装不下时，把最老的一段压成摘要。

    三个条件都不满足就直接返回已有摘要（可能是 None，即走原来的整条丢弃）：
    还没被覆盖的消息够多、总长度确实超过触发线、以及摘要本身没失败。
    """
    if not settings.context_summary_enabled or not history:
        return conversation.summary

    keep = max(1, runtime_config.get_setting("context_summary_keep_messages"))
    already = conversation.summary_message_count or 0
    pending_end = len(history) - keep
    budget = runtime_config.get_setting("context_max_chars")
    trigger_ratio = runtime_config.get_setting("context_summary_trigger_ratio")
    # A few large turns can overflow before a full summary batch accumulates.
    fixed = len(system_prompt) + len(conversation.summary or "")
    live = sum(len(message.content) + _PER_MESSAGE_OVERHEAD for message in history[already:])
    if fixed + live > budget and len(history) - already > 1:
        retained = fixed + len(history[-1].content) + _PER_MESSAGE_OVERHEAD
        cut = len(history) - 1
        while cut > already:
            cost = len(history[cut - 1].content) + _PER_MESSAGE_OVERHEAD
            if retained + cost > budget * trigger_ratio:
                break
            retained += cost
            cut -= 1
        pending_end = max(pending_end, cut)
    # 还没攒够一批就不摘要：否则每轮都要多调一次模型，得不偿失
    if pending_end <= already or (pending_end - already < keep and fixed + live <= budget):
        if already > 0:
            recorder.event(
                "history.summarize_suppressed",
                reason="no_new_batch",
                covered_messages=already,
                history_messages=len(history),
            )
            record_runtime_event(kind="context_summary", status="suppressed")
        return conversation.summary

    # Count only the live tail and the summary. Covered history must not trigger paid re-summarization.
    if fixed + live <= budget * trigger_ratio:
        return conversation.summary

    # 摘要压缩也是一次模型调用：必须走网关。
    # 否则它就是一条绕过配额的暗路——「一次运行调了 6 次模型」，
    # 配额只看得见其中 5 次。
    gateway = build_gateway(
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
        recorder.event("history.summarize_failed", covered_messages=already)
        record_runtime_event(kind="context_summary", status="failed")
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
    source_chars = sum(len(message.content) for message in history[already:pending_end])
    source_text = "\n".join(message.content for message in history[already:pending_end])
    quality = evaluate_summary(source_text, outcome.text)
    quality_low = (
        quality["semantic_similarity"] < settings.context_summary_semantic_threshold
        or quality["factual_consistency"] < settings.context_summary_factual_threshold
    )
    recorder.event(
        "history.summarized",
        summarized_messages=pending_end - already,
        covered_messages=conversation.summary_message_count,
        summary_chars=len(outcome.text),
        compression_ratio=round(len(outcome.text) / max(1, source_chars), 6),
        quality="degraded" if outcome.degraded else "low" if quality_low else "normal",
        **quality,
    )
    record_runtime_event(
        kind="context_summary",
        status=outcome.degraded or ("low_quality" if quality_low else "normal"),
    )
    if outcome.degraded:
        recorder.event(
            "history.summarize_degraded",
            mode=outcome.degraded,
            summarized_messages=pending_end - already,
            summary_chars=len(outcome.text),
        )
    return conversation.summary
