import json
import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import log_event
from app.models.entities import (
    Agent,
    ToolInvocation,
)
from app.services.governance import guardrails, sensitivity
from app.services.governance.policy import PolicyEngine
from app.services.model_providers.model_gateway import (
    ToolCall,
)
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

logger = logging.getLogger(__name__)


def apply_tool_search(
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
    return {
        tool.name
        for tool in ToolRegistry(db).list_enabled()
        if tool.read_only and engine.evaluate_tool(agent_id=agent_id, tool=tool).allowed
    }


def available_tool_specs(db: Session, *, agent: Agent) -> list[dict[str, Any]]:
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
        if engine.directory_guard_enabled(agent.id) and not engine.tool_has_directory_isolation(tool):
            # 目录隔离开了，但该工具的执行路径没有接入隔离（例如执行器未启用时的
            # shell.exec）：不提供给模型，避免它把整轮耗在「调用—被拒」上。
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


def moderated_tool_result_message(
    db: Session, call: ToolCall, outcome: ToolCallOutcome, offloaded: str | None = None
) -> dict[str, Any]:
    message = tool_result_message(call, outcome, offloaded)
    # 数据面审核（FR-5）：工具结果在回灌模型之前过一遍。
    # **落库的 invocation 保持原文**——那是证据；这里改的只是给模型看的那份。
    guard = guardrails.check_surface(db, message["content"], "tool_result", level=sensitivity.run_level())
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
