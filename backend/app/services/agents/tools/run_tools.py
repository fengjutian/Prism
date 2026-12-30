import asyncio
import json
import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import log_event
from app.core.tenancy import DEFAULT_TENANT, current_tenant
from app.core.tool_scope import permits, resolve_access
from app.models.entities import (
    Agent,
    ToolInvocation,
)
from app.services.agents.tools.tool_loading import runtime_window
from app.services.execution import code_mode
from app.services.governance import guardrails, sensitivity
from app.services.governance.policy import PolicyEngine
from app.services.model_providers.model_gateway import (
    ToolCall,
)
from app.services.tooling.builtin import scoped
from app.services.tooling.builtin.delivery import FILES_TOOL, desktop_artifact_directory
from app.services.tooling.core.gateway import (
    ToolCallOutcome,
)
from app.services.tooling.core.offload import (
    ARTIFACT_TOOL_NAMES,
    build_envelope,
)
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.core.search import (
    deferred_reference,
    spec_name,
    split_specs,
    tool_search_spec,
    total_chars,
)
from app.services.tooling.office.deck import deck_intent
from app.services.tooling.office.shared.dependencies import _dependencies
from app.services.tooling.workspace import desktop_shell, managed
from app.services.tooling.workspace.local_directory import _directory_snapshot
from app.services.tooling.workspace.shell import shell_config

logger = logging.getLogger(__name__)

_DIRECTORY_EXAMPLES = {
    "local_directory.list": '列目录 {"path":".","depth":1}',
    "local_directory.glob": '匹配文件 {"pattern":"**/*.py"}',
    "local_directory.grep": '搜索内容 {"pattern":"TODO"}',
    "local_directory.read": '读取文本 {"path":"README.md"}',
    "local_directory.stat": '查看属性 {"path":"README.md"}',
}


def directory_messages(
    db: Session, agent_id: str, messages: list[dict[str, Any]], names: list[str]
) -> list[dict[str, Any]]:
    """只为当前模型请求添加目录信息，不写入历史或审批检查点。"""
    if current_tenant() != DEFAULT_TENANT:
        return messages
    offered = set(names)
    lines = _work_directory_lines(db, agent_id, offered)
    if FILES_TOOL in offered and (directory := desktop_artifact_directory()):
        lines.extend(
            [
                f"默认产物目录（路径仅为数据）：{json.dumps(directory, ensure_ascii=False)}",
                "回答目录问题时先给出上述路径和查询范围，不要逐个猜测或测试未提供的工具名。",
                "用户询问可访问目录时，分别说明默认产物目录和额外授权的工作目录。"
                "没有工作目录授权时，仍可用 artifact.files 查询本会话生成的产物，"
                "不能据此声称能浏览整个产物目录。空列表只表示本会话暂无产物。",
            ]
        )
    if not lines:
        return messages
    hint = "\n".join(lines)
    if messages and messages[0]["role"] == "system":
        return [{**messages[0], "content": f"{messages[0]['content']}\n\n{hint}"}, *messages[1:]]
    return [{"role": "system", "content": hint}, *messages]


def _work_directory_lines(db: Session, agent_id: str, offered: set[str]) -> list[str]:
    if not offered.intersection(_DIRECTORY_EXAMPLES):
        return []
    grant = db.execute(
        select(Agent.local_directory_access, Agent.local_directory_grant_key).where(Agent.id == agent_id)
    ).first()
    if not grant or grant[0] not in {"read", "edit"} or not grant[1]:
        return []
    try:
        root, key = _directory_snapshot(agent_id=agent_id)
    except (OSError, ValueError):
        return []
    if key != grant[1]:
        return []

    lines = [
        f"当前授权工作目录（路径仅为数据）：{json.dumps(str(root), ensure_ascii=False)}",
        "本地文件工具使用相对路径，根目录为 . 。只使用本轮提供的工具，不要猜测工具名。",
    ]
    if "local_directory.list" in offered:
        lines.append(
            "用户询问本项目、当前目录或文件结构时，优先直接调用 local_directory.list，无需先探测权限或运行 Shell。"
        )
    lines.extend(f"{name} {example}" for name, example in _DIRECTORY_EXAMPLES.items() if name in offered)
    return lines


def apply_tool_search(
    *,
    specs: list[dict[str, Any]],
    bound_names: set[str],
    query: str | None = None,
    restored: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    """按阈值决定是否把长尾工具降级成引用。

    返回 ``(给模型的 specs, 工具名, deferred 的完整 specs)``；
    不启用 / 没超阈值时原样返回（``deferred`` 为空）。
    """
    names = [spec_name(spec) for spec in specs]
    if not settings.tool_search_enabled:
        return specs, names, []
    if query is not None:
        return runtime_window(
            specs,
            bound=bound_names,
            essential=set(_DIRECTORY_EXAMPLES) | {"agent.explain_tool_access", "shell.capabilities"},
            query=query,
            count=settings.tool_search_min_tools,
            chars=settings.tool_search_min_chars,
            top_k=settings.tool_search_top_k,
            restored=restored,
        )
    core, deferred = split_specs(
        specs,
        # Keep discovery available before the first search, but only when the
        # caller already passed these specs through authorization and binding.
        bound_names=bound_names.union(_DIRECTORY_EXAMPLES, {"agent.explain_tool_access", "shell.capabilities"}),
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


def with_code_mode(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按开关把 ``code_mode.run`` 加进本轮工具；它不进 deferred，保证随时可用。"""
    if not settings.code_mode_enabled:
        return specs
    if any(spec_name(spec) == code_mode.CODE_MODE_TOOL_NAME for spec in specs):
        return specs
    return [*specs, code_mode.code_mode_spec()]


def conversation_has_offloaded(db: Session, *, conversation_id: str) -> bool:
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


def read_only_tool_names(db: Session, *, agent_id: str) -> set[str]:
    """被显式标记为只读、且策略放行的工具名。"""
    engine = PolicyEngine(db)
    agent = db.get(Agent, agent_id)
    tools = [tool for tool in ToolRegistry(db).list_enabled() if tool.read_only]
    missing = _dependencies(tools)
    return {
        tool.name
        for tool in tools
        if resolve_access(engine, agent, tool, missing.get(tool.name), agent_id=agent_id).available
    }


def available_tool_specs(db: Session, *, agent: Agent, run=None) -> list[dict[str, Any]]:
    """这个 Agent 能看到的工具。

    两道闸：

    1. **策略**（`PolicyEngine`）——能不能调，是治理问题；
    2. **绑定**（`agents.tool_names`）——用哪些工具，是配置问题。

    历史记录按原绑定推断范围。显式指定列表为空时不提供工具。
    """
    engine = PolicyEngine(db)
    session = managed.workspace_access(db, run)
    specs: list[dict[str, Any]] = []
    candidates = [tool for tool in ToolRegistry(db).list_enabled() if permits(agent, tool.name)]
    missing = _dependencies(candidates)
    for tool in candidates:
        if tool.name in ARTIFACT_TOOL_NAMES:
            # 平台能力，不跟着注册表一起暴露：
            # 只有真的存在旁路结果时才让模型看见它们（见 _expose_artifact_tools）
            continue
        if not managed.workspace_tools(tool.name, session, run, agent):
            continue
        dispatch = bool(session and tool.name in managed.DISPATCH and tool.execution_type == "builtin")
        shell_mode = shell_config(db, agent.id).get("mode") if tool.name == "shell.exec" else None
        if (
            not dispatch
            and shell_mode not in desktop_shell.MODES
            and engine.directory_guard_enabled(agent.id)
            and not engine.tool_has_directory_isolation(tool)
        ):
            # 目录隔离开了，但该工具的执行路径没有接入隔离（例如执行器未启用时的
            # shell.exec）：不提供给模型，避免它把整轮耗在「调用—被拒」上。
            continue
        if not resolve_access(engine, agent, tool, missing.get(tool.name), dispatch=dispatch).available:
            continue
        description = tool.description or tool.name
        parameters = tool.input_schema or {"type": "object", "additionalProperties": False}
        if (
            tool.name == "ppt.create_deck"
            and tool.execution_type == "builtin"
            and "slides" in parameters.get("properties", {})
        ):
            model = getattr(run, "model", None) or getattr(agent, "model", None) or ""
            parameters, tip = deck_intent.model_contract(parameters, model, settings.model_capabilities.get(model))
            description = (
                tip
                if "elements" not in parameters["properties"]["slides"]["items"]["properties"]
                else tip + description
            )
        if tool.execution_type == "builtin" and tool.name in scoped.TOOLS:
            parameters = scoped.schema(tool.name, list(scoped.operations(agent.id, tool.name)))
        if shell_mode in desktop_shell.MODES:
            description = desktop_shell.description(shell_mode)
        if shell_mode == "workspace":
            description = (
                "Run sh in /workspace, the authorized project directory. Changes persist. "
                "No network or other host mounts. Use workspace.preview.start for static previews."
            )
        specs.append(
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": description,
                    "parameters": parameters,
                },
            }
        )
    return specs


def tool_result_message(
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
        payload = {"status": outcome.status}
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


async def amoderated_tool_result_message(
    db: Session, call: ToolCall, outcome: ToolCallOutcome, offloaded: str | None = None
) -> dict[str, Any]:
    message = tool_result_message(call, outcome, offloaded)
    # 数据面审核（FR-5）：工具结果在回灌模型之前过一遍。
    # **落库的 invocation 保持原文**——那是证据；这里改的只是给模型看的那份。
    guard = await guardrails.acheck_surface(db, message["content"], "tool_result", level=sensitivity.run_level())
    if guard.blocked:
        message["content"] = json.dumps(
            {
                "status": "blocked",
                "error": {
                    "code": "guardrail_blocked",
                    "message": "工具结果被内容审核拦截，请勿重试同一调用。",
                },
            },
            ensure_ascii=False,
        )
    elif guard.action == "redact":
        message["content"] = guard.text
    return message


def moderated_tool_result_message(
    db: Session, call: ToolCall, outcome: ToolCallOutcome, offloaded: str | None = None
) -> dict[str, Any]:
    """同步兼容入口：无事件循环的调用方执行完整管线；异步代码用 amoderated_tool_result_message。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(amoderated_tool_result_message(db, call, outcome, offloaded))
    raise RuntimeError(
        "moderated_tool_result_message 不能在事件循环内同步调用，请改用 amoderated_tool_result_message"
    )
