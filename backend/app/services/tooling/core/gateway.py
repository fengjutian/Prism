"""受控工具调用网关。

严格按顺序执行，任何一步不通过都不会进入下一步：

1. **Tool Registry** —— 工具必须已注册且启用；
2. **JSON Schema** —— 参数必须符合工具声明的契约；
3. **Policy Engine** —— 服务端策略必须放行（默认拒绝）；
4. **Audit** —— 决策先落审计，再执行（失败也留痕）；
5. **Execution** —— 只执行内建白名单实现。

每次调用都会写一条 ``ToolInvocation``，并至少写一条 ``AuditLog``。
网关自己负责提交，保证审计记录不会因为上层回滚而丢失。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import headless_run_var, principal_key_id_var, principal_var
from app.core.telemetry import record_tool, span
from app.core.tenancy import current_tenant
from app.core.tool_scope import permits, resolve_access
from app.db.result import affected_rows
from app.models.entities import (
    Agent,
    Conversation,
    KnowledgeBase,
    NetworkEgressEvent,
    Run,
    Team,
    ToolApproval,
    ToolInvocation,
    ToolReceipt,
    now_utc,
)
from app.services.agents.collaboration.subagents import (
    SPAWN_BATCH_TOOL_NAME,
    SPAWN_TOOL_NAME,
    ensure_spawn_batch_tool,
    ensure_spawn_tool,
    run_subagent,
    run_subagent_batch,
)
from app.services.artifacts.service import ArtifactStore
from app.services.audit.service import AuditService, agent_actor
from app.services.connectors.instances import resolve_connector_server
from app.services.execution.executor_client import ExecutorLogLine
from app.services.execution.run_analysis import analyze
from app.services.execution.runs import explain_stop
from app.services.governance import abac, guardrails, sensitivity
from app.services.governance.approvals import (
    APPROVAL_PENDING,
    default_steps,
    expiry_from_now,
    snapshot_steps,
)
from app.services.governance.policy import PolicyEngine
from app.services.governance.secrets import resolve_arguments as resolve_secret_arguments
from app.services.governance.task_budget import charge_task_budget
from app.services.governance.tool_quota import charge as charge_tool_quota
from app.services.identity.teams import member_agent_ids as team_member_ids
from app.services.integrations.plugin_config import resolve_config as resolve_plugin_config
from app.services.integrations.plugin_hooks import apply_after_tool, apply_before_tool
from app.services.knowledge_base import graph
from app.services.knowledge_base.knowledge import (
    KNOWLEDGE_TOOL_NAME,
    agent_allowed,
    ensure_knowledge_tool,
    search_chunks,
)
from app.services.memory_store.tools import MEMORY_TOOL_NAMES, ensure_memory_tools, run_memory_tool
from app.services.tooling import api_examples, api_lab, developer_catalog, window_scope
from app.services.tooling.builtin import scoped
from app.services.tooling.builtin.agents import (
    ACCESS_TOOL,
    AGENT_LIST_TOOL,
    ensure_access_tool,
    ensure_agent_list_tool,
    explain_access,
    run_agent_list,
)
from app.services.tooling.builtin.ask_user import ASK_USER_TOOL, ensure_ask_user_tool
from app.services.tooling.builtin.computer import (
    COMPUTER_TOOL_NAMES,
    ensure_computer_tools,
    run_computer_tool,
)
from app.services.tooling.builtin.cron import CRON_TOOL_NAMES, ensure_cron_tools, run_cron_tool
from app.services.tooling.builtin.current_time import CURRENT_TIME_TOOL, ensure_current_time_tool
from app.services.tooling.builtin.delivery import (
    DELIVER_TOOL,
    FILES_TOOL,
    ensure_deliver_tool,
    run_deliver_tool,
    run_files_tool,
)
from app.services.tooling.builtin.git import GIT_TOOL_NAMES, run_git_tool
from app.services.tooling.builtin.installed_software import INSTALLED_SOFTWARE_TOOL, ensure_installed_software_tool
from app.services.tooling.builtin.media import MEDIA_IMAGE_TOOL, ensure_media_tools, run_media_image
from app.services.tooling.builtin.media_audio import (
    MEDIA_AUDIO_TOOL,
    ensure_media_audio_tools,
    run_media_audio,
)
from app.services.tooling.builtin.media_video import (
    MEDIA_VIDEO_STATUS_TOOL,
    MEDIA_VIDEO_TOOL,
    ensure_media_video_tools,
    run_media_generate_video,
    run_media_video_status,
)
from app.services.tooling.builtin.skills import SKILL_TOOL_NAMES, run_skill_tool
from app.services.tooling.builtin.todos import TODO_TOOL, ensure_todo_tool, run_write_todos
from app.services.tooling.builtin.video import VIDEO_SLIDESHOW_TOOL, ensure_video_tools, run_video_slideshow
from app.services.tooling.builtin.voice import (
    VOICE_TRANSCRIBE_TOOL,
    ensure_voice_tools,
    run_voice_transcribe,
)
from app.services.tooling.builtin.web import WEB_TOOL_NAMES, ensure_web_tools, run_web_tool
from app.services.tooling.core import work_progress
from app.services.tooling.core.executor import execute_tool
from app.services.tooling.core.offload import (
    ARTIFACT_LIST_TOOL_NAME,
    ARTIFACT_READ_TOOL_NAME,
    ARTIFACT_TOOL_NAMES,
    ensure_artifact_tools,
    list_offloaded,
    read_slice,
)
from app.services.tooling.core.receipts import finish_receipt, operation_field, reserve
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.deck import deck_studio
from app.services.tooling.office.local import local_catalog, local_files
from app.services.tooling.office.shared.dependencies import _dependencies
from app.services.tooling.workspace import desktop_shell, managed, project_shell, sqlite_tools
from app.services.tooling.workspace.directory_tree import TREE_TOOL_NAMES
from app.services.tooling.workspace.local_directory import (
    CREATE_TOOL_NAME,
    DOCUMENT_TOOL_NAME,
    DOWNLOAD_TOOL_NAME,
    EDIT_TOOL_NAME,
    EXPORT_ZIP_TOOL_NAME,
    LOCAL_DIRECTORY_TOOLS,
    LOCAL_DIRECTORY_WRITE_TOOLS,
    MKDIR_TOOL_NAME,
    MOVE_TOOL_NAME,
    authorized_local_directory,
    create_local_file,
    download_local_file,
    edit_local_file,
    modify_local_file,
    move_requires_approval,
    read_local_document,
)
from app.services.usage_reporting.quota import QuotaScope

logger = logging.getLogger(__name__)

STATUS_SUCCEEDED = "succeeded"
STATUS_DENIED = "denied"
STATUS_FAILED = "failed"
# 需要人工审批：没有执行，运行会暂停并落检查点
STATUS_PENDING_APPROVAL = "pending_approval"


def _network_event_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _network_event_port(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None


def _renderer_of(tool: Any) -> str:
    """从工具定义里取前端渲染器名。

    插件在清单里声明 ``ui.renderer``，注册时写进 ``config``；这里读出来
    随结果一起发给前端，前端据此选内置渲染器。非插件工具没有这个键，
    返回空串表示用默认渲染器（JSON）。
    """
    config = getattr(tool, "config", None)
    if not isinstance(config, dict):
        return ""
    renderer = config.get("renderer")
    return renderer if isinstance(renderer, str) else ""


def _renderer_from_result(result: Any) -> str:
    """兼容 Octop 插件返回的 ``{"octop_ui": {"renderer": ...}}`` 包络。"""
    payload = result
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return ""
    if not isinstance(payload, dict):
        return ""
    hint = payload.get("octop_ui")
    if not isinstance(hint, dict):
        return ""
    renderer = hint.get("renderer")
    return renderer.strip() if isinstance(renderer, str) else ""


@dataclass(frozen=True)
class ToolCallOutcome:
    invocation_id: str
    tool_name: str
    status: str
    allowed: bool
    reason: str
    result: dict[str, Any] | None = None
    # 前端渲染器名（插件清单里的 ui.renderer）。空串表示用默认渲染器。
    renderer: str = ""
    error_code: str | None = None
    error_message: str | None = None
    approval_id: str | None = None
    mcp_service: str | None = None
    mounted_skills: tuple[str, ...] = ()


def _mounted_skill_names(config: dict[str, Any], arguments: dict[str, Any]) -> tuple[str, ...]:
    """Read only skill names after the executor has resolved its declared mounts."""
    names: dict[str, None] = {}
    for item in config.get("inputs") or []:
        if not isinstance(item, dict) or item.get("source") != "skill":
            continue
        value = arguments.get(str(item.get("argument") or ""))
        if isinstance(value, str):
            name, separator, _ = value.partition(":")
            if separator and name.strip():
                names[name.strip()] = None
    return tuple(names)


def enforce_task_scope(
    db: Session,
    run_id: str,
    tool_name: str,
    arguments: dict[str, Any],
    agent_id: str | None,
    conversation_id: str | None,
) -> None:
    """运行快照只能缩权。父任务的约束同样适用于派生任务。"""
    active = db.get(Run, run_id)
    seen: set[str] = set()
    while active is not None:
        scope = (active.chat_controls or {}).get("task_scope")
        reason = ""
        if active.id in seen:
            reason = "invalid_lineage"
        elif scope is not None:
            expected = scope.get(tool_name) if isinstance(scope, dict) else None
            if active.id == run_id and (active.agent_id != agent_id or active.conversation_id != conversation_id):
                reason = "identity_mismatch"
            elif not isinstance(expected, dict):
                reason = "tool_out_of_scope"
            elif any(
                key not in arguments
                or json.dumps(arguments[key], sort_keys=True) != json.dumps(value, sort_keys=True)
                for key, value in expected.items()
            ):
                reason = "argument_out_of_scope"
        seen.add(active.id)
        if not reason and active.parent_run_id:
            active = db.get(Run, active.parent_run_id)
            if active is None:
                reason = "missing_parent"
            else:
                continue
        if reason:
            hit = guardrails.GuardrailHit(None, "task_scope", "task_scope", "block", reason)
            guardrails.security_event(db, hit, tool_name, run_id)
            raise AppError(ErrorCode.POLICY_DENIED, "工具调用超出任务授权范围", status_code=403)
        break


async def enforce_tool_argument_guardrail(
    db: Session, tool_name: str, arguments: dict[str, Any], run_id: str
) -> None:
    """工具入参级内容检查：命令 / SQL / 元数据地址等注入特征在进入执行前拦下。"""
    payload = json.dumps(arguments, ensure_ascii=False, sort_keys=True, default=str)
    result = await guardrails.acheck_surface(
        db, payload, "tool_args", level=sensitivity.run_level(), run_id=run_id
    )
    if result.blocked:
        raise AppError(
            ErrorCode.POLICY_DENIED,
            "工具参数未通过内容审核",
            status_code=403,
            details={"surface": "tool_args", "rules": sorted({hit.rule for hit in result.hits})},
        )


def _require_tool_access(db, agent_id, tool, *, dispatch=False):
    requester = db.get(Agent, agent_id, populate_existing=True) if agent_id else None
    missing = _dependencies([tool]).get(tool.name)
    access = resolve_access(PolicyEngine(db), requester, tool, missing, dispatch=dispatch, agent_id=agent_id)
    decision = access.decision
    if not access.bound:
        tools = tool.name
        raise AppError(
            ErrorCode.TOOL_NOT_BOUND,
            f"当前 Agent 未绑定 {tools}，请检查工具绑定。",
            status_code=403,
            details={"missing_tools": [tool.name]},
        )
    if access.error_code == ErrorCode.DEPENDENCY_MISSING:
        raise AppError(
            ErrorCode.DEPENDENCY_MISSING,
            "工具缺少运行依赖。",
            status_code=409,
            details={"missing_dependencies": missing},
        )
    if not access.available:
        raise AppError(
            ErrorCode.POLICY_DENIED,
            "策略拒绝该工具调用",
            status_code=403,
            details={"reason": decision.reason},
        )
    return decision


class ToolGateway:
    def __init__(self, db: Session) -> None:
        self._db = db

    async def invoke(
        self,
        *,
        run_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        agent_id: str | None = None,
        conversation_id: str | None = None,
        approved: bool = False,
        invocation_id: str | None = None,
        offered_tools: list[str] | None = None,
        on_log: Callable[[ExecutorLogLine], None] | None = None,
    ) -> ToolCallOutcome:
        """受控调用的入口：套一层 span 与指标，主体逻辑在 _invoke。"""
        with span("tool.call", **{"tool.name": tool_name, "tenant.id": current_tenant()}) as current:
            outcome = await self._invoke(
                run_id=run_id,
                tool_name=tool_name,
                arguments=arguments,
                agent_id=agent_id,
                conversation_id=conversation_id,
                approved=approved,
                invocation_id=invocation_id,
                offered_tools=offered_tools,
                on_log=on_log,
            )
            current.set_attribute("tool.status", outcome.status)
            current.set_attribute("tool.allowed", outcome.allowed)
            record_tool(status=outcome.status)
            return outcome

    async def _confirm_effect(self, tool, invocation, offered_tools):
        """Accept only a correlated, positive receipt from an authorized read-only MCP tool."""
        field = operation_field(tool)
        if not field:
            return False
        name = tool.input_schema.get("x-prism-status-tool")
        if not isinstance(name, str) or not name or name == tool.name:
            return False
        if offered_tools is not None and name not in offered_tools:
            return False
        probe = ToolRegistry(self._db).get_enabled(name)
        if (
            probe.execution_type != "mcp"
            or not probe.read_only
            or probe.requires_approval
            or probe.approval_flow_id
        ):
            return False
        config = tool.config or {}
        if not config.get("server") or any(
            config.get(key) != (probe.config or {}).get(key) for key in ("server", "connector_instance_id")
        ):
            return False
        operation = invocation.arguments[field]
        outcome = await self.invoke(
            run_id=invocation.run_id,
            agent_id=invocation.agent_id,
            conversation_id=invocation.conversation_id,
            tool_name=name,
            arguments={field: operation},
            offered_tools=offered_tools,
        )
        if outcome.status != STATUS_SUCCEEDED or not isinstance(outcome.result, dict):
            return False
        text = outcome.result.get("text")
        if not isinstance(text, str) or len(text) > 65536:
            return False
        evidence = json.loads(text)
        return (
            isinstance(evidence, dict)
            and evidence.get(field) == operation
            and evidence.get("status") == "succeeded"
        )

    async def _invoke(
        self,
        *,
        run_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        agent_id: str | None = None,
        conversation_id: str | None = None,
        approved: bool = False,
        invocation_id: str | None = None,
        offered_tools: list[str] | None = None,
        on_log: Callable[[ExecutorLogLine], None] | None = None,
    ) -> ToolCallOutcome:
        audit = AuditService(self._db)
        # 审批通过的重放会带上原 invocation id：复用那条记录，避免一次逻辑调用留两行
        if tool_name in {"ppt_notes", "ppt_set_notes", "ppt.set_notes"}:
            tool_name, arguments = local_catalog.normalize_notes(tool_name, arguments)
        if tool_name == "ppt.create_deck":
            arguments = deck_studio.normalize_diagrams(arguments)
        arguments = local_catalog.archive_arguments(tool_name, arguments)
        invocation = self._db.get(ToolInvocation, invocation_id) if invocation_id else None
        if invocation and invocation.status in {"running", STATUS_SUCCEEDED}:
            raise AppError(ErrorCode.CONFLICT, "此工具请求已执行或正在执行，请查看原调用结果。", status_code=409)
        if (
            invocation
            and invocation.status == STATUS_FAILED
            and self._db.scalar(select(ToolReceipt.id).where(ToolReceipt.invocation_id == invocation.id))
        ):
            # Never overwrite the evidence needed for effect review on approval replay.
            raise AppError(
                ErrorCode.CONFLICT,
                "相同操作正在执行或结果尚未确认，已阻止重复执行。请先核实操作结果。",
                status_code=409,
            )
        if invocation is None:
            invocation = ToolInvocation(
                run_id=run_id,
                agent_id=agent_id,
                conversation_id=conversation_id,
                tool_name=tool_name,
                arguments=arguments,
                status=STATUS_DENIED,
                started_at=now_utc(),
            )
            self._db.add(invocation)
        else:
            invocation.status = STATUS_DENIED
            invocation.error_code = None
            invocation.error_message = None
            invocation.finished_at = None
        self._db.flush()

        registry = ToolRegistry(self._db)
        # artifact.read / artifact.list 是平台能力：按需在当前租户注册一次。
        # 注册表里已经查得到（哪怕被管理员停用）就不动，听管理员的。
        if tool_name in ARTIFACT_TOOL_NAMES:
            ensure_artifact_tools(self._db)
        # 记忆工具同样是平台能力：启动时按租户播种，这里兜底一次按需注册。
        if tool_name in MEMORY_TOOL_NAMES:
            ensure_memory_tools(self._db)
        # 联网工具同理：按 WEB_* 配置决定注册哪几个（web_search 需要搜索服务）。
        if tool_name in WEB_TOOL_NAMES:
            ensure_web_tools(self._db)
        if tool_name == MEDIA_IMAGE_TOOL:
            ensure_media_tools(self._db)
        if tool_name == MEDIA_AUDIO_TOOL:
            ensure_media_audio_tools(self._db)
        if tool_name == VOICE_TRANSCRIBE_TOOL:
            ensure_voice_tools(self._db)
        if tool_name in {MEDIA_VIDEO_TOOL, MEDIA_VIDEO_STATUS_TOOL}:
            ensure_media_video_tools(self._db)
        if tool_name == VIDEO_SLIDESHOW_TOOL:
            ensure_video_tools(self._db)
        # 时间工具是平台能力：被清理/迁移掉也要能自愈。
        if tool_name == CURRENT_TIME_TOOL:
            ensure_current_time_tool(self._db)
        # 本机软件清单同理：启动时播种，调用前兜底注册一次。
        if tool_name == INSTALLED_SOFTWARE_TOOL:
            ensure_installed_software_tool(self._db)
        # 待办与产物交付同样是平台能力：按需兜底注册。
        if tool_name == TODO_TOOL:
            ensure_todo_tool(self._db)
        if tool_name in {DELIVER_TOOL, FILES_TOOL}:
            ensure_deliver_tool(self._db)
        if tool_name == ACCESS_TOOL:
            ensure_access_tool(self._db)
        if tool_name == AGENT_LIST_TOOL:
            ensure_agent_list_tool(self._db)
        if tool_name in CRON_TOOL_NAMES:
            ensure_cron_tools(self._db)
        if tool_name == ASK_USER_TOOL:
            ensure_ask_user_tool(self._db)
        # 电脑操作工具由总开关控制：关着时一个都不注册，这里也不会补注册。
        if tool_name in COMPUTER_TOOL_NAMES:
            ensure_computer_tools(self._db)
        # 这两类工具在启动时按租户播种；新租户 / 首次调用时兜底一次。
        if tool_name == SPAWN_TOOL_NAME:
            ensure_spawn_tool(self._db)
        if tool_name == SPAWN_BATCH_TOOL_NAME:
            ensure_spawn_batch_tool(self._db)
        if tool_name == KNOWLEDGE_TOOL_NAME:
            ensure_knowledge_tool(self._db)

        # ---- 第 1~3 步：存在性 → 参数契约 → 服务端策略 ----
        try:
            tool = registry.get_enabled(tool_name)
            enforce_task_scope(self._db, run_id, tool_name, arguments, agent_id, conversation_id)
            if offered_tools is not None and tool_name not in offered_tools:
                # 只给模型看过部分工具时，模型只能调用其中的工具；未经提供的工具
                # 即使已注册、策略放行，也不接受模型侧发起的调用。
                _require_tool_access(self._db, agent_id, tool)
                raise AppError(
                    ErrorCode.TOOL_NOT_OFFERED,
                    "该工具未在本轮提供给模型，已拒绝执行",
                    status_code=403,
                    details={"tool_name": tool_name},
                )
            desktop = None
            if approved and tool_name in project_shell.EXEC:
                arguments = dict(arguments)
                desktop = arguments.pop(desktop_shell.SNAPSHOT, None)
            if tool_name == "shell.exec":
                desktop = desktop_shell.context(self._db, agent_id)
                if approved:
                    arguments = dict(arguments)
                    snapshot = arguments.pop(desktop_shell.SNAPSHOT, None)
                    if snapshot != desktop:
                        raise desktop_shell.changed()
            registry.validate_arguments(tool, arguments)
            await enforce_tool_argument_guardrail(self._db, tool_name, arguments, run_id)
            if tool_name in scoped.TOOLS and tool.execution_type == "builtin":
                scoped.resolve(agent_id, tool_name, arguments)
            dispatch = False
            if agent_id and (
                tool_name in scoped.TOOLS
                or tool_name in local_catalog.TOOLS
                or tool_name.startswith(
                    ("local_directory.", "workspace.", "git.", "shell.", "code.", "database.", "spawn_subagent")
                )
            ):
                active = self._db.get(Run, run_id)
                session = managed.workspace_access(self._db, active)
                if session:
                    actor = self._db.get(Agent, agent_id)
                    if (
                        not actor
                        or active is None
                        or active.agent_id != agent_id
                        or active.conversation_id != conversation_id
                        or not managed.workspace_tools(tool_name, session, active, actor)
                    ):
                        raise AppError(ErrorCode.POLICY_DENIED, "该操作不属于当前团队授权工作区", status_code=403)
                    dispatch = tool_name in managed.DISPATCH
                    if dispatch and session.workspace_grants is not None:
                        managed.workspace_driver(self._db, run_id, agent_id)
            decision = _require_tool_access(self._db, agent_id, tool, dispatch=dispatch)
            # ---- 第 3.5 步：before_tool 钩子 ----
            # 放在审批快照**之前**：审批人看到的参数必须就是真正执行的参数。
            # 反过来（快照后再让钩子改写）等于钩子可以绕过人工审批。
            # 审批通过后的重放直接用已批准的参数，不再跑钩子——否则钩子能把
            # 批准过的调用改成别的内容。放在策略之后：策略拒绝的调用不该
            # 触发第三方钩子代码。
            if not approved:
                arguments = await apply_before_tool(
                    self._db, agent_id=agent_id, tool_name=tool_name, arguments=arguments
                )
                # 钩子是第三方代码：改写后必须重新过 Schema，不能成为绕过校验的后门。
                registry.validate_arguments(tool, arguments)
                await enforce_tool_argument_guardrail(self._db, tool_name, arguments, run_id)
            if tool_name in project_shell.EXEC:
                if not self._db.get(Run, run_id):
                    raise AppError(
                        ErrorCode.POLICY_DENIED,
                        "请在 Agent 对话中发起项目执行，以便审批后继续运行。",
                        status_code=403,
                    )
                for required in project_shell.dependencies(tool_name, arguments):
                    required_tool = registry.get_enabled(required)
                    access = PolicyEngine(self._db).evaluate_tool(agent_id=agent_id, tool=required_tool)
                    actor = self._db.get(Agent, agent_id) if agent_id else None
                    enforce_task_scope(self._db, run_id, required, {}, agent_id, conversation_id)
                    if (
                        not actor
                        or not access.allowed
                        or access.approval_flow_id
                        or required_tool.approval_flow_id
                        or not permits(actor, required)
                        or (offered_tools is not None and required not in offered_tools)
                    ):
                        raise AppError(
                            ErrorCode.POLICY_DENIED,
                            f"请检查 {required} 的授权和绑定。配置独立审批流时请直接调用原工具。",
                            status_code=403,
                        )
                current_project = project_shell.snapshot(self._db, agent_id or "", tool_name, arguments)
                if approved and desktop != current_project:
                    raise desktop_shell.changed()
                desktop = current_project
            # 团队会话里的派发只能落在成员上。写在授权阶段而不是执行阶段：
            # 模型完全可以生成一个不在团队里的 agent_id，必须在派生运行之前拒掉，
            # 而且「不可授权」应该表现为 denied，而不是执行失败。
            if tool_name in {SPAWN_TOOL_NAME, SPAWN_BATCH_TOOL_NAME} and conversation_id:
                conversation = self._db.get(Conversation, conversation_id)
                if conversation is not None and conversation.team_id:
                    allowed = team_member_ids(self._db, conversation.team_id)
                    tasks = (arguments.get("tasks") or []) if tool_name == SPAWN_BATCH_TOOL_NAME else [arguments]
                    targets = [str(item.get("agent_id") or "") for item in tasks]
                    targets.extend(
                        str(item["reviewer_agent_id"]) for item in tasks if item.get("reviewer_agent_id")
                    )
                    targets.extend(
                        str(candidate) for item in tasks for candidate in item.get("candidate_agent_ids", [])
                    )
                    denied = [target for target in targets if target not in allowed]
                    if denied:
                        raise AppError(
                            ErrorCode.POLICY_DENIED,
                            "只能把任务派给团队成员",
                            status_code=403,
                            details={"agent_ids": denied},
                        )
                    if tool_name == SPAWN_BATCH_TOOL_NAME:
                        team = self._db.get(Team, conversation.team_id)
                        if team is not None:
                            arguments = {
                                **arguments,
                                "_team_policy": {
                                    "team_id": team.id,
                                    "max_concurrency": team.max_concurrency,
                                    "max_runs": team.max_runs_per_batch,
                                    "token_budget": team.token_budget_per_batch,
                                    "cost_budget_micros": team.cost_budget_micros_per_batch,
                                    "aggregation_strategy": team.aggregation_strategy,
                                },
                            }
            enforce_task_scope(self._db, run_id, tool_name, arguments, agent_id, conversation_id)
            move_approval = False
            if tool_name == MOVE_TOOL_NAME:
                owner = self._db.get(Agent, agent_id) if agent_id else None
                move_approval = move_requires_approval(
                    arguments, grant_key=owner.local_directory_grant_key if owner else None
                )
        except AppError as exc:
            return self._denied(invocation, audit, exc, run_id=run_id, agent_id=agent_id)

        # ---- 第 4 步：放行决策先落审计 ----
        audit.record(
            action="tool.invoke",
            actor=agent_actor(agent_id),
            resource=f"tool:{tool_name}",
            decision="allow",
            reason=decision.reason,
            detail={
                "run_id": run_id,
                "conversation_id": conversation_id,
                "argument_keys": sorted(arguments),
                "permissions": tool.permissions,
            },
        )

        # ---- 第 4.5 步：HITL 审批门 ----
        # 策略已放行，但该工具要求人工确认：不执行，落一条待审批记录，
        # 由运行时暂停这次运行。approved=True 表示这次是审批通过后的重放。
        #
        # 审批链可以来自工具默认值，也可以被命中的策略规则覆盖（更具体的规则优先，
        # 与策略本身的匹配口径一致）。flow_id 为空时是单步审批，与旧行为完全一致。
        approval_flow_id = decision.approval_flow_id or getattr(tool, "approval_flow_id", None)
        # 没有可回答的用户时（工作流节点等 headless 运行），提问工具不该把流程
        # 挂在一个没人能点的审批上：直接放行到内置兜底实现，让模型按假设继续。
        ask_without_user = tool_name == ASK_USER_TOOL and headless_run_var.get()
        if (
            (desktop or tool.requires_approval or approval_flow_id or move_approval)
            and not approved
            and not ask_without_user
        ):
            approval = ToolApproval(
                run_id=run_id,
                invocation_id=invocation.id,
                agent_id=agent_id,
                conversation_id=conversation_id,
                tool_name=tool_name,
                arguments={**arguments, desktop_shell.SNAPSHOT: desktop} if desktop else arguments,
                flow_id=approval_flow_id,
                steps=(snapshot_steps(self._db, approval_flow_id) if approval_flow_id else default_steps()),
                current_step=0,
                expires_at=expiry_from_now(),
                status=APPROVAL_PENDING,
            )
            self._db.add(approval)
            invocation.status = STATUS_PENDING_APPROVAL
            self._db.flush()
            audit.record(
                action="tool.approval.requested",
                actor=agent_actor(agent_id),
                resource=f"tool:{tool_name}",
                decision="ask",
                reason="该工具需要人工审批",
                detail={
                    "run_id": run_id,
                    "approval_id": approval.id,
                    "argument_keys": sorted(arguments),
                },
            )
            # 这里必须自己提交：另外三条出口（拒绝 / 失败 / 成功）都提交了，
            # 只有挂起这条不提交的话，走「直接调用工具」接口时审批记录会随
            # 会话关闭一起回滚——调用方拿到 pending_approval 却再也找不到它。
            self._db.commit()
            return ToolCallOutcome(
                invocation_id=invocation.id,
                tool_name=tool_name,
                status=STATUS_PENDING_APPROVAL,
                allowed=True,
                reason="等待人工审批",
                approval_id=approval.id,
            )

        # ---- 第 4.5 步：按工具调用次数配额 ----
        # 放在审批之后：挂起的调用还没真正发生，不该扣次数；
        # 审批通过后的重放复用同一个 invocation id，charge 会识别为「已扣过」。
        # 内部调用（定时任务、记忆提炼）没有 key，会落到 user / agent / tenant / global。
        principal = principal_var.get()
        try:
            charge_tool_quota(
                self._db,
                QuotaScope(
                    key_id=principal_key_id_var.get(),
                    user_id=principal.user_id if principal is not None else None,
                    agent_id=agent_id,
                    tenant_id=current_tenant(),
                ),
                tool_name=tool_name,
                invocation_id=invocation.id,
            )
        except AppError as exc:
            return self._denied(invocation, audit, exc, run_id=run_id, agent_id=agent_id)

        try:
            charge_task_budget(self._db, conversation_id, tool_name=tool_name, arguments=arguments)
        except AppError as exc:
            return self._denied(invocation, audit, exc, run_id=run_id, agent_id=agent_id)

        # ---- 第 4.6 步：解析 secret 占位符 ----
        # Fingerprint the validated post-hook template, never expanded credentials.
        template = dict(arguments)
        # 放在审批之后、执行之前：
        # - 审批人看到的是「用到哪个 secret」而不是明文；
        # - 落库的 arguments（invocation / approval）仍然是模板，明文不落库；
        # - 审批重放时会重新解析，所以轮换 secret 之后重放拿到的是新值。
        if agent_id:
            agent = self._db.get(Agent, agent_id)
            if agent is not None:
                try:
                    if tool_name == "ppt.create_deck" and tool.execution_type == "builtin":
                        # slides[i].elements[j].visual.series[k].values[n] has nine edges.
                        arguments, used_secrets = resolve_secret_arguments(self._db, agent, arguments, max_depth=9)
                    else:
                        arguments, used_secrets = resolve_secret_arguments(self._db, agent, arguments)
                    if tool_name == MOVE_TOOL_NAME and used_secrets:
                        raise AppError(ErrorCode.POLICY_DENIED, "工具调用超出任务授权范围", status_code=403)
                except AppError as exc:
                    return self._denied(invocation, audit, exc, run_id=run_id, agent_id=agent_id)
                if used_secrets:
                    audit.record(
                        action="secret.use",
                        actor=agent_actor(agent_id),
                        resource=f"run:{run_id}",
                        decision="allow",
                        reason="工具参数引用了 secret（只记名称，不记值）",
                        detail={
                            "run_id": run_id,
                            "tool": tool_name,
                            "secrets": sorted(set(used_secrets)),
                        },
                    )

        # ---- 第 5 步：执行 ----
        try:
            field = operation_field(tool)
            if field:
                if arguments.get(field) != template.get(field) or template.get(field) != invocation.arguments.get(
                    field
                ):
                    raise AppError(ErrorCode.VALIDATION_ERROR, "工具业务键配置无效。", status_code=422)
                invocation.arguments = template
            receipt, original = reserve(self._db, invocation, tool)
        except AppError as exc:
            return self._denied(invocation, audit, exc, run_id=run_id, agent_id=agent_id)
        if original is not None:
            if tool_name in {managed.WRITE, managed.EDIT, managed.DELIVER}:
                try:
                    current = managed.workspace_driver(self._db, run_id, agent_id)
                    workspace = managed.ManagedWorkspace(current) if isinstance(current, str) else current
                    digest = await asyncio.to_thread(managed.file_revision, workspace, arguments["path"])
                    if digest != (original.result or {}).get("sha256"):
                        raise AppError(
                            ErrorCode.CONFLICT, "文件已更新，不能复用旧结果。请重新读取最新版本。", status_code=409
                        )
                except AppError as exc:
                    return self._denied(invocation, audit, exc, run_id=run_id, agent_id=agent_id)
            invocation.status = STATUS_SUCCEEDED
            invocation.finished_at = now_utc()
            invocation.result = original.result
            audit.record(
                action="tool.reused",
                actor=agent_actor(agent_id),
                resource=f"tool:{tool_name}",
                decision="allow",
                reason="同一运行已成功执行",
                detail={"source": original.id, "run_id": run_id},
            )
            self._db.commit()
            return ToolCallOutcome(
                invocation_id=invocation.id,
                tool_name=tool_name,
                status=STATUS_SUCCEEDED,
                allowed=True,
                reason="已复用成功结果",
                result=original.result,
                renderer=_renderer_of(tool),
            )
        mcp_service = None
        mounted_skills: tuple[str, ...] = ()
        try:
            if tool.execution_type == "builtin" and tool.name in MEMORY_TOOL_NAMES:
                result = await run_memory_tool(tool.name, arguments, db=self._db, agent_id=agent_id)
            elif tool.execution_type == "builtin" and tool.name in WEB_TOOL_NAMES:
                # Persist the invocation before HTTP so SQLite can serve other sessions.
                web_tool_name = tool.name
                invocation.status = "running"
                self._db.commit()
                try:
                    result = await run_web_tool(web_tool_name, arguments, db=self._db)
                except AppError:
                    raise  # The gateway records the tool error and audit below.
                except (asyncio.CancelledError, Exception) as exc:
                    invocation.status = STATUS_FAILED
                    invocation.error_code = (
                        "run_cancelled" if isinstance(exc, asyncio.CancelledError) else "internal_error"
                    )
                    invocation.finished_at = now_utc()
                    self._db.commit()
                    raise
            elif tool.execution_type == "builtin" and tool.name == MEDIA_IMAGE_TOOL:
                result = await run_media_image(
                    self._db,
                    arguments,
                    run_id=run_id or "",
                    invocation_id=invocation.id,
                )
            elif tool.execution_type == "builtin" and tool.name == MEDIA_AUDIO_TOOL:
                result = await run_media_audio(
                    self._db,
                    arguments,
                    run_id=run_id or "",
                    invocation_id=invocation.id,
                )
            elif tool.execution_type == "builtin" and tool.name == VOICE_TRANSCRIBE_TOOL:
                result = await run_voice_transcribe(self._db, arguments)
            elif tool.execution_type == "builtin" and tool.name == MEDIA_VIDEO_TOOL:
                result = run_media_generate_video(
                    self._db,
                    arguments,
                    run_id=run_id,
                    invocation_id=invocation.id,
                    agent_id=agent_id,
                    conversation_id=conversation_id,
                )
            elif tool.execution_type == "builtin" and tool.name == MEDIA_VIDEO_STATUS_TOOL:
                result = run_media_video_status(self._db, arguments)
            elif tool.execution_type == "builtin" and tool.name == VIDEO_SLIDESHOW_TOOL:
                result = await run_video_slideshow(
                    self._db,
                    arguments,
                    run_id=run_id or "",
                    invocation_id=invocation.id,
                )
            elif tool.execution_type == "builtin" and tool.name == DELIVER_TOOL:
                # 交付要读产物表并做租户可读性判断，走网关分支。
                result = run_deliver_tool(self._db, arguments)
            elif tool.execution_type == "builtin" and tool.name == FILES_TOOL:
                # 产物清单按会话归档：需要 conversation_id 才能圈定范围。
                result = run_files_tool(self._db, arguments, conversation_id=conversation_id)
            elif tool.execution_type == "builtin" and tool.name in {
                "run.timeline",
                "run.compare",
                "run.compare_tools",
            }:
                result = analyze(self._db, tool.name, arguments, run_id, agent_id, conversation_id)
            elif tool.execution_type == "builtin" and tool.name == "run.explain_stop":
                result = explain_stop(self._db, arguments.get("run_id"), run_id, agent_id, conversation_id)
            elif tool.execution_type == "builtin" and tool.name == ACCESS_TOOL:
                result = explain_access(self._db, arguments["tool_name"], agent_id, offered_tools)
            elif tool.execution_type == "builtin" and tool.name == AGENT_LIST_TOOL:
                # 列 Agent 要读 agents 表（按租户过滤），同样走网关分支。
                result = run_agent_list(self._db, arguments, current_agent_id=agent_id)
            elif tool.execution_type == "builtin" and tool.name == TODO_TOOL:
                # 待办落到会话上（跨运行保留），所以需要 db + conversation_id。
                result = run_write_todos(arguments, db=self._db, conversation_id=conversation_id)
            elif tool.execution_type == "builtin" and tool.name == "shell.capabilities":
                engine = PolicyEngine(self._db)
                result = {"tools": {}}
                for candidate in registry.list_enabled():
                    if candidate.name in project_shell.TOOLS:
                        access = engine.evaluate_tool(agent_id=agent_id, tool=candidate)
                        result["tools"][candidate.name] = {
                            "allowed": access.allowed,
                            "reason": access.reason,
                            "approval": bool(
                                candidate.requires_approval
                                or candidate.name in project_shell.EXEC
                                or access.approval_flow_id
                                or candidate.approval_flow_id
                            ),
                        }
            elif tool.execution_type == "builtin" and tool.name in developer_catalog.WINDOWS:
                if not approved or not tool.requires_approval or not agent_id:
                    raise AppError(
                        ErrorCode.POLICY_DENIED, "未绑定可用的 Windows 窗口或审批配置无效", status_code=403
                    )
                result = await asyncio.to_thread(window_scope.execute, agent_id, tool.name, arguments)
            elif tool.execution_type == "builtin" and tool.name in local_catalog.TOOLS:
                actor = self._db.get(Agent, agent_id, populate_existing=True) if agent_id else None
                if tool.name not in local_catalog.READ and (not actor or actor.local_directory_access != "edit"):
                    raise AppError(
                        ErrorCode.POLICY_DENIED, "生成文档或媒体产物需要本地目录编辑权限。", status_code=403
                    )
                grant = project_shell.grant_for(self._db, agent_id or "")
                if tool.name in api_examples.LIVE:
                    result = await asyncio.to_thread(api_lab.execute, agent_id, grant, tool.name, arguments)
                else:
                    # 空元组 = 不带作用域；带上模板来源时才有三元组。
                    # 显式标注为变长元组：写死 tuple[str, str, str] 时空元组
                    # （tuple[()]）赋不进去，mypy 会反过来报 assignment 错。
                    scope: tuple[str, ...] = ()
                    if tool.name == "ppt.create_deck" and actor and arguments == template:
                        scope = (actor.tenant_id, actor.id, conversation_id or run_id)
                    with work_progress.track(scope, on_log):
                        result = await local_files.execute(
                            self._db, invocation.id, run_id, tool.name, arguments, grant
                        )
            elif tool.execution_type == "builtin" and tool.name in sqlite_tools.TOOLS:
                grant = project_shell.grant_for(self._db, agent_id or "")
                result = await asyncio.wait_for(
                    asyncio.to_thread(sqlite_tools.inspect, tool.name, arguments, grant),
                    timeout=tool.timeout_seconds,
                )
            elif tool.execution_type == "builtin" and tool.name in project_shell.TOOLS:
                result = await project_shell.execute(self._db, agent_id or "", tool, arguments, desktop)
            elif tool.execution_type == "builtin" and tool.name in CRON_TOOL_NAMES:
                # 定时任务只能看/改当前 Agent 自己的任务（见 cron_tools）。
                result = run_cron_tool(
                    self._db,
                    tool.name,
                    arguments,
                    agent_id=agent_id or "",
                    conversation_id=conversation_id,
                )
            elif tool.execution_type == "builtin" and tool.name == KNOWLEDGE_TOOL_NAME:
                # 知识库检索要读 DB，和子代理一样走网关分支
                base_id = str(arguments.get("knowledge_base_id") or "")
                query = str(arguments.get("query") or "")

                base = (
                    self._db.scalar(select(KnowledgeBase).where(KnowledgeBase.id == base_id)) if base_id else None
                )
                if base is None:
                    result = {"count": 0, "hits": [], "hint": "知识库不存在或不属于当前租户"}
                elif not agent_allowed(base, agent_id):
                    # 读取门：不返回任何内容，按策略拒绝处理（会被审计与计数）
                    raise AppError(
                        ErrorCode.POLICY_DENIED,
                        "当前 Agent 无权读取该知识库",
                        status_code=403,
                        details={"knowledge_base_id": base_id},
                    )
                else:
                    principal = principal_var.get()
                    if principal is not None:
                        abac.enforce(
                            self._db, principal, action="read", resource_type="knowledge_base", resource=base
                        )
                    run = self._db.scalar(select(Run).where(Run.id == run_id))
                    filters = run.knowledge_filters if run is not None else {}
                    if run is None and conversation_id:
                        conversation = self._db.scalar(
                            select(Conversation).where(Conversation.id == conversation_id)
                        )
                        if conversation is not None:
                            filters = conversation.knowledge_filters
                    hits = search_chunks(
                        self._db,
                        knowledge_base_id=base_id,
                        query=query,
                        category=str((filters or {}).get("category", "")),
                        source=str((filters or {}).get("source", "")),
                        tags=tuple((filters or {}).get("tags") or ()),
                        name_contains=str((filters or {}).get("name_contains", "")),
                    )
                    result = {
                        "count": len(hits),
                        "hits": [hit.to_dict() for hit in hits],
                        "hint": (
                            "回答时用 hits 里的 citation 标注来源，例如「先冻结非必要支出 [1]」。"
                            if hits
                            else "知识库里没有命中。不要重复同一查询：改用 memory_search、"
                            "web_search / web_fetch 查公网，或直接向用户说明缺口；"
                            "hits 非空时仍按 citation 标注来源。"
                        ),
                    }
                    if settings.knowledge_graph_enabled:
                        graph_payload = graph.graph_search(
                            self._db,
                            base_id,
                            query,
                            limit=8,
                            principal=principal,
                        )
                        if graph_payload["facts"] or graph_payload["chunks"] or graph_payload["communities"]:
                            result["graph"] = graph_payload
            elif tool.execution_type == "builtin" and tool.name in managed.NAMES:
                scope = managed.workspace_driver(self._db, run_id, agent_id)
                result = await managed.managed_action(
                    scope,
                    tool.name,
                    arguments,
                    db=self._db,
                    run_id=run_id,
                    invocation_id=invocation.id,
                    offered=offered_tools,
                )
            elif tool.execution_type == "builtin" and tool.name == SPAWN_TOOL_NAME:
                # 子代理不是普通工具实现：它要派生一次完整运行（自己的会话与 Run）
                result = await run_subagent(self._db, arguments=arguments, parent_run_id=run_id)
            elif tool.execution_type == "builtin" and tool.name == SPAWN_BATCH_TOOL_NAME:
                result = await run_subagent_batch(self._db, arguments=arguments, parent_run_id=run_id)
            elif tool.execution_type == "builtin" and tool.name == ARTIFACT_READ_TOOL_NAME:
                # 取回被旁路的大结果：要读 DB，走网关分支
                result = read_slice(
                    self._db,
                    invocation_id=str(arguments.get("invocation_id") or ""),
                    agent_id=agent_id,
                    conversation_id=conversation_id,
                    offset=int(arguments.get("offset") or 0),
                    limit=arguments.get("limit"),
                )
            elif tool.execution_type == "builtin" and tool.name == ARTIFACT_LIST_TOOL_NAME:
                # 找回旁路结果：同样要读 DB，作用域与取回一致（同 Agent + 同会话）
                result = list_offloaded(
                    self._db,
                    agent_id=agent_id,
                    conversation_id=conversation_id,
                    limit=arguments.get("limit"),
                    tool_name=str(arguments.get("tool_name") or "") or None,
                )
            elif tool.execution_type == "builtin" and tool.name in SKILL_TOOL_NAMES:
                # 技能管理工具：要读写 DB，还可能往外网取东西——
                # 丢线程池跑，别把事件循环堵住。
                result = await asyncio.to_thread(
                    run_skill_tool,
                    self._db,
                    tool_name,
                    arguments,
                    agent_id=agent_id,
                )
            elif tool.execution_type == "builtin" and tool.name in GIT_TOOL_NAMES:
                # git 工具：在本机跑 git 子进程，同样丢线程池。
                # 目录隔离开启时，把 Agent 的授权目录传下去，让 git 目标也收紧到该目录内。
                directory_root = None
                if PolicyEngine(self._db).directory_guard_enabled(agent_id):
                    directory_root = authorized_local_directory(
                        agent.local_directory_grant_key if agent is not None else None
                    )
                result = await asyncio.to_thread(
                    run_git_tool,
                    tool_name,
                    arguments,
                    directory_root=directory_root,
                    directory_access=agent.local_directory_access if agent is not None else None,
                )
            elif tool.execution_type == "builtin" and tool.name == DOWNLOAD_TOOL_NAME:
                if agent is None or not agent.local_directory_grant_key:
                    raise AppError(ErrorCode.POLICY_DENIED, "本地目录授权无效", status_code=403)
                result = await asyncio.wait_for(
                    download_local_file(arguments, grant_key=agent.local_directory_grant_key),
                    timeout=tool.timeout_seconds,
                )
            elif tool.execution_type == "builtin" and tool.name == DOCUMENT_TOOL_NAME:
                # 读文档/图片要落产物（图片进视觉通道），需要 db / run / invocation 上下文
                if agent is None or not agent.local_directory_grant_key:
                    raise AppError(ErrorCode.POLICY_DENIED, "本地目录授权无效", status_code=403)
                result = await asyncio.wait_for(
                    asyncio.to_thread(
                        read_local_document,
                        arguments,
                        grant_key=agent.local_directory_grant_key,
                        db=self._db,
                        run_id=run_id,
                        invocation_id=invocation.id,
                    ),
                    timeout=tool.timeout_seconds,
                )
            elif (
                tool.execution_type == "builtin"
                and tool.name in LOCAL_DIRECTORY_WRITE_TOOLS
                and tool.name not in {MKDIR_TOOL_NAME, EXPORT_ZIP_TOOL_NAME, MOVE_TOOL_NAME}
                and agent_id
                and agent is not None
                and agent.local_directory_grant_key
            ):
                grant_key = agent.local_directory_grant_key

                def record_checkpoint(before: str | None, after: str) -> None:
                    invocation.file_checkpoint = {
                        "grant_key": grant_key,
                        "path": arguments["path"],
                        "before": before,
                        "after": after,
                    }
                    self._db.commit()

                if tool.name == EDIT_TOOL_NAME:
                    # 片段替换：唯一命中校验 + 与整文件重写同一套 checkpoint。
                    result = edit_local_file(arguments, grant_key=grant_key, before_write=record_checkpoint)
                else:
                    write_file = create_local_file if tool.name == CREATE_TOOL_NAME else modify_local_file
                    result = write_file(arguments, grant_key=grant_key, before_write=record_checkpoint)
            elif tool.execution_type == "builtin" and tool.name in COMPUTER_TOOL_NAMES:
                # 电脑操作在网关这里分发：执行层的内建实现拿不到 db 会话，
                # 而产物登记与审计要用。键鼠三类恒走审批链（工具自带
                # requires_approval），授权缺失时直接拒绝。
                result = await run_computer_tool(
                    self._db,
                    arguments,
                    name=tool.name,
                    run_id=run_id,
                    invocation_id=invocation.id,
                )
            else:
                # 连接器工具：服务器地址与凭证在数据库里，执行层拿不到会话，
                # 所以由网关解析好后传下去（见 services/connectors/instances.py）。
                # 非连接器工具传 None，执行层的解析路径逐字节不变。
                mcp_server = None
                if tool.execution_type == "mcp":
                    server = (tool.config or {}).get("server")
                    if isinstance(server, str) and re.fullmatch(r"(?:conn:[\w.-]{1,64}:)?[\w.-]{1,128}", server):
                        mcp_service = server
                if tool.execution_type == "mcp" and (tool.config or {}).get("connector_instance_id"):
                    resolved = await resolve_connector_server(
                        self._db,
                        str((tool.config or {}).get("server") or ""),
                        agent_id=agent_id,
                    )
                    mcp_server = resolved.spec if resolved is not None else None
                result = await execute_tool(
                    tool,
                    arguments,
                    invocation_id=invocation.id,
                    run_id=run_id,
                    artifact_store=ArtifactStore(self._db),
                    on_log=on_log,
                    directory_restricted=(
                        tool.execution_type in {"plugin", "executor"}
                        and PolicyEngine(self._db).directory_guard_enabled(agent_id)
                    ),
                    directory_grant_key=(
                        agent.local_directory_grant_key
                        if agent_id
                        and agent is not None
                        and (tool_name in LOCAL_DIRECTORY_TOOLS or tool_name in TREE_TOOL_NAMES)
                        else None
                    ),
                    tool_config=(
                        resolve_plugin_config(self._db, agent_id=agent_id, tool_name=tool_name)
                        if tool.execution_type == "plugin" and agent_id
                        else desktop
                    ),
                    agent_id=agent_id,
                    mcp_server=mcp_server,
                )
                if tool.execution_type == "executor":
                    mounted_skills = _mounted_skill_names(tool.config or {}, arguments)
        except (AppError, TimeoutError, ConnectionError, httpx.TransportError) as failure:
            if isinstance(failure, AppError):
                tool_error = failure
            elif isinstance(failure, TimeoutError | httpx.TimeoutException):
                tool_error = AppError(
                    ErrorCode.TOOL_TIMEOUT, f"工具执行超时（{tool.timeout_seconds}s）", status_code=504
                )
            else:
                tool_error = AppError(ErrorCode.TOOL_EXECUTION_FAILED, "工具执行失败", status_code=502)
            uncertain = receipt is not None and (
                not isinstance(failure, AppError)
                or tool_error.code == ErrorCode.TOOL_TIMEOUT
                or (
                    tool_error.code == ErrorCode.TOOL_EXECUTION_FAILED
                    and isinstance(tool_error.__cause__, TimeoutError | ConnectionError | httpx.TransportError)
                )
            )
            if receipt is not None and tool_error.code == ErrorCode.MCP_ERROR:
                uncertain = True
            if uncertain:
                tool_error = AppError(
                    tool_error.code,
                    "工具执行结果尚未确认，请核实外部操作是否已生效，切勿直接重试。",
                    status_code=tool_error.status_code,
                )
            if tool_name in {SPAWN_TOOL_NAME, SPAWN_BATCH_TOOL_NAME}:
                logger.warning(
                    "subagent tool execution failed",
                    extra={
                        "fields": {
                            "parent_run_id": run_id,
                            "agent_id": agent_id,
                            "invocation_id": invocation.id,
                            "error_code": tool_error.code,
                            "error_message": tool_error.message,
                            "exception_type": type(tool_error).__name__,
                        }
                    },
                    exc_info=True,
                )
            invocation.status = STATUS_FAILED
            invocation.error_code = tool_error.code
            invocation.error_message = tool_error.message
            invocation.finished_at = now_utc()
            # mkdir 是原子操作，失败说明目录没有创建。释放回执，允许修正父目录后重试；
            # 其它写入失败仍保留回执，避免真实副作用被重复执行。
            definitive_mkdir_failure = (
                tool_name == "local_directory.mkdir"
                and tool_error.code == ErrorCode.TOOL_EXECUTION_FAILED
                and not uncertain
            )
            if receipt and (
                definitive_mkdir_failure
                or tool_error.code
                in {
                    ErrorCode.CONFLICT,
                    ErrorCode.VALIDATION_ERROR,
                    ErrorCode.POLICY_DENIED,
                    ErrorCode.NOT_FOUND,
                }
            ):
                self._db.delete(receipt)
            audit.record(
                action="tool.execute.failed",
                actor=agent_actor(agent_id),
                resource=f"tool:{tool_name}",
                decision=None,
                reason=tool_error.message,
                detail={
                    "run_id": run_id,
                    "code": tool_error.code,
                    "invocation_id": invocation.id,
                    "outcome_uncertain": uncertain,
                },
            )
            self._db.commit()
            if uncertain and tool.execution_type == "mcp":
                try:
                    confirmed = await self._confirm_effect(tool, invocation, offered_tools)
                except Exception:
                    self._db.rollback()
                    confirmed = False
                if confirmed:
                    # The write's response was lost. Preserve its failed transport
                    # record and record the verified effect separately.
                    updated = self._db.execute(
                        update(ToolReceipt)
                        .where(
                            ToolReceipt.id == receipt.id,
                            ToolReceipt.invocation_id == invocation.id,
                            ToolReceipt.review.is_(None),
                        )
                        .values(review="applied")
                    )
                    if affected_rows(updated) == 1:
                        audit.record(
                            action="tool.effect.confirmed",
                            actor=agent_actor(agent_id),
                            resource=f"invocation:{invocation.id}",
                            decision="allow",
                            reason="已通过只读查询确认外部操作生效，请勿重复执行。",
                            detail={"run_id": run_id, "tool": tool_name},
                        )
                        tool_error = AppError(
                            ErrorCode.CONFLICT, "已通过只读查询确认外部操作生效，请勿重复执行。", status_code=409
                        )
                    self._db.commit()
            return ToolCallOutcome(
                invocation_id=invocation.id,
                tool_name=tool_name,
                status=STATUS_FAILED,
                mcp_service=mcp_service,
                allowed=True,
                reason=decision.reason,
                error_code=tool_error.code,
                error_message=tool_error.message,
            )

        # ---- 第 6 步：after_tool 钩子 ----
        # 失败一律放行（见 plugin_hooks 的模块说明）：工具已经成功了，
        # 不能让「后处理挂了」把它变成失败。
        try:
            result = await apply_after_tool(self._db, agent_id=agent_id, tool_name=tool_name, result=result)
        except Exception:
            logger.warning("after_tool hook failed, ignored", exc_info=True)

        if tool.execution_type == "executor" and isinstance(result, dict):
            violations = result.get("violations")
            if isinstance(violations, list) and violations:
                audit_entry = audit.record(
                    action="network.egress.denied",
                    actor=agent_actor(agent_id),
                    resource=f"tool:{tool_name}",
                    decision="deny",
                    reason="出口代理拒绝网络目标",
                    detail={
                        "run_id": run_id,
                        "invocation_id": invocation.id,
                        "count": len(violations),
                        "violations": violations,
                    },
                    run_id=run_id,
                )
                for violation in violations:
                    if not isinstance(violation, dict):
                        continue
                    raw_port = violation.get("port")
                    self._db.add(
                        NetworkEgressEvent(
                            audit_log_id=audit_entry.id,
                            run_id=run_id,
                            invocation_id=invocation.id,
                            agent_id=agent_id,
                            tool_name=tool_name,
                            job_id=_network_event_text(violation.get("user")),
                            event_time=_network_event_text(violation.get("time")),
                            protocol=_network_event_text(violation.get("protocol")),
                            method=_network_event_text(violation.get("method")),
                            host=_network_event_text(violation.get("host")),
                            port=_network_event_port(raw_port),
                            reason=_network_event_text(violation.get("reason")),
                        )
                    )

        invocation.status = STATUS_SUCCEEDED
        invocation.result = result
        invocation.finished_at = now_utc()
        finish_receipt(self._db, receipt, invocation)
        self._db.commit()

        logger.info(
            "tool invoked",
            extra={
                "fields": {
                    "run_id": run_id,
                    "tool": tool_name,
                    "status": STATUS_SUCCEEDED,
                    "agent_id": agent_id,
                }
            },
        )
        return ToolCallOutcome(
            invocation_id=invocation.id,
            tool_name=tool_name,
            status=STATUS_SUCCEEDED,
            allowed=True,
            reason=decision.reason,
            result=result,
            renderer=_renderer_of(tool) or _renderer_from_result(result),
            mcp_service=mcp_service,
            mounted_skills=mounted_skills,
        )

    def _denied(
        self,
        invocation: ToolInvocation,
        audit: AuditService,
        exc: AppError,
        *,
        run_id: str,
        agent_id: str | None,
    ) -> ToolCallOutcome:
        invalid = exc.code == ErrorCode.TOOL_ARGUMENTS_INVALID
        invocation.status = STATUS_FAILED if invalid else STATUS_DENIED
        invocation.error_code = exc.code
        invocation.error_message = exc.message
        invocation.finished_at = now_utc()
        audit.record(
            action="tool.invoke",
            actor=agent_actor(agent_id),
            resource=f"tool:{invocation.tool_name}",
            decision=None if invalid else "deny",
            reason=exc.message,
            detail={
                "run_id": run_id,
                "code": exc.code,
                # 参数内容不落审计，只记录键名，避免把敏感数据写进日志。
                "argument_keys": sorted(invocation.arguments or {}),
            },
        )
        self._db.commit()

        logger.info(
            "tool arguments invalid" if invalid else "tool invocation denied",
            extra={
                "fields": {
                    "run_id": run_id,
                    "tool": invocation.tool_name,
                    "code": exc.code,
                    "agent_id": agent_id,
                }
            },
        )
        return ToolCallOutcome(
            invocation_id=invocation.id,
            tool_name=invocation.tool_name,
            status=invocation.status,
            allowed=False,
            reason=exc.message,
            error_code=exc.code,
            error_message=exc.message,
        )
