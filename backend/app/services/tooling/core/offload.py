"""大 payload 旁路（Artifact Offload）。

**问题**：工具返回的结果会整块进模型上下文，而上下文预算只有
`CONTEXT_MAX_CHARS`（默认 24000 字符）。一条 22KB 的搜索结果能吃掉 94% 的预算，
把前面的对话全部挤出去（`build_messages` 只能整条丢弃历史，切不出一条消息）。

**做法**：在「工具执行完、消息进模型前」把**数据面**（大 payload）与**控制面**
（状态 + 摘要 + 引用）分开。模型看到的是一个信封，不含数据本体；完整结果本来
就在 `ToolInvocation.result` 里，没有丢——模型可以用 `artifact.read` 按需取回。

设计稿见 `docs/features/tools/tool-result-offload.md`。
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import runtime_config
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.telemetry import span
from app.models.entities import ToolDefinition, ToolInvocation
from app.services.tooling.builtin.current_time import CURRENT_TIME_TOOL
from app.services.tooling.builtin.web import WEB_FETCH_TOOL, WEB_SEARCH_TOOL
from app.services.tooling.core.output_schemas import output_schema_for

logger = logging.getLogger(__name__)

# 取回旁路结果的内建工具名。
ARTIFACT_READ_TOOL_NAME = "artifact.read"
# 找回旁路结果的内建工具名：不知道 invocation_id 时先列一遍。
ARTIFACT_LIST_TOOL_NAME = "artifact.list"
ARTIFACT_TOOL_NAMES = frozenset({ARTIFACT_READ_TOOL_NAME, ARTIFACT_LIST_TOOL_NAME})

# 平台内建只读工具：没有策略规则命中时默认放行（显式 deny 仍然生效）。
#
# 联网工具也在这里：它们只把 URL / 检索词发出去，不碰文件系统、不写库，
# 属于「模型查资料」的基础能力。要求每个租户先手工加一条 allow 规则才能
# 联网，实际效果就是**所有 Agent 都不会联网**——知识库查不到时它只能编。
DEFAULT_ALLOWED_TOOLS = frozenset(
    {
        ARTIFACT_READ_TOOL_NAME,
        ARTIFACT_LIST_TOOL_NAME,
        "memory_search",
        "memory_save",
        "memory_get",
        # 知识库检索：只读、租户内，且每次调用还要过 per-KB 的 Agent 白名单与 ABAC。
        # 不放行它，等于「库建好了、模型却永远查不到」。
        "knowledge_search",
        "write_todos",
        "send_file_to_user",
        # 列本会话产物：只读、按会话归档，交付前找 artifact_id 用。
        "artifact.files",
        "agent_list",
        "agent.explain_tool_access",
        "run.explain_stop",
        "run.timeline",
        "run.compare",
        "run.compare_tools",
        # 定时任务只默认放行「看」：写操作会产生持续运行成本，必须显式授权。
        "cronjob.list",
        # 提问本身没有副作用；副作用是「暂停等回答」，由 requires_approval 管。
        "ask_user_question",
        WEB_SEARCH_TOOL,
        WEB_FETCH_TOOL,
        CURRENT_TIME_TOOL,
    }
)

ARTIFACT_READ_DESCRIPTION = "读取被旁路的大工具结果的一段切片（按字符偏移取）"

ARTIFACT_READ_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "invocation_id": {"type": "string"},
        "offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1},
    },
    "required": ["invocation_id"],
    "additionalProperties": False,
}

ARTIFACT_LIST_DESCRIPTION = "列出本会话里被旁路的大工具结果（时间倒序，带 preview），用来找回忘记的 invocation_id"

ARTIFACT_LIST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "tool_name": {"type": "string", "maxLength": 120},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50},
    },
    "additionalProperties": False,
}

# 列表里每条只露这么多字符：够判断「值不值得读」，又不至于把列表撑成第二个大结果。
ARTIFACT_LIST_PREVIEW_CHARS = 160
DEFAULT_ARTIFACT_LIST_LIMIT = 20
MAX_ARTIFACT_LIST_LIMIT = 50


def serialize_result(result: Any) -> str | None:
    """结果的可序列化文本；不可序列化返回 None（不旁路，保持现状）。"""
    if result is None:
        return None
    try:
        return json.dumps(result, ensure_ascii=False)
    except (TypeError, ValueError):
        return None


def should_offload(*, status: str, serialized: str | None) -> bool:
    """是否剥离。条件全部满足才剥离，任一不满足保持现状。

    - 只剥离成功的结果：失败与被拒的信息通常很小，而且对模型判断很重要；
    - 不可序列化的结果不剥离：拿不到稳定的切片就没必要引用。
    """
    if not settings.tool_result_offload_enabled:
        return False
    if status != "succeeded":
        return False
    if serialized is None:
        return False
    return len(serialized) >= runtime_config.get_setting("tool_result_offload_chars")


def build_envelope(*, invocation_id: str, serialized: str) -> dict[str, Any]:
    """模型侧看到的信封：状态 + 摘要 + 引用，**不含数据本体**。

    保留 preview 与 chars，是为了让模型判断「这份结果值不值得再读一次」，
    而不是盲目调用取回工具。
    """
    return {
        "status": "succeeded",
        "result_omitted": True,
        "artifact": {
            "invocation_id": invocation_id,
            "chars": len(serialized),
            "sha256": hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
            "preview": serialized[: settings.tool_result_preview_chars],
        },
        "hint": (
            "结果过大已旁路。需要细节时调用 artifact.read(invocation_id, offset, limit)，不要凭 preview 猜测；"
            "忘了 invocation_id 就先调用 artifact.list 列出本会话的旁路结果。"
        ),
    }


def read_slice(
    db: Session,
    *,
    invocation_id: str,
    agent_id: str | None,
    conversation_id: str | None,
    offset: int = 0,
    limit: int | None = None,
) -> dict[str, Any]:
    """取回一次调用结果的切片。

    租户隔离靠 ORM 层强制：`ToolInvocation` 属于 `TenantScoped`，
    别的租户的 invocation_id 查不到（自然变成 404）。
    """
    if not invocation_id:
        raise AppError(
            ErrorCode.TOOL_ARGUMENTS_INVALID,
            "artifact.read 需要 invocation_id",
            status_code=422,
        )

    invocation = db.scalar(
        select(ToolInvocation).where(
            ToolInvocation.id == invocation_id,
            ToolInvocation.agent_id == agent_id,
            ToolInvocation.conversation_id == conversation_id,
            ToolInvocation.offloaded.is_(True),
        )
    )
    if invocation is None or agent_id is None:
        raise AppError(
            ErrorCode.TOOL_NOT_FOUND,
            "调用记录不存在",
            status_code=404,
        )

    serialized = serialize_result(invocation.result)
    if serialized is None:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "该调用没有可读取的结果",
            status_code=409,
        )

    offset = max(0, int(offset or 0))
    # 单次上限与旁路阈值一致：避免"读回来又爆"
    threshold = runtime_config.get_setting("tool_result_offload_chars")
    cap = max(1, min(int(limit or threshold), threshold))
    chunk = serialized[offset : offset + cap]
    return {
        "invocation_id": invocation.id,
        "tool_name": invocation.tool_name,
        "offset": offset,
        "limit": cap,
        "total_chars": len(serialized),
        "text": chunk,
        "eof": offset + len(chunk) >= len(serialized),
    }


def list_offloaded(
    db: Session,
    *,
    agent_id: str | None,
    conversation_id: str | None,
    limit: int | None = None,
    tool_name: str | None = None,
) -> dict[str, Any]:
    """列出本会话里被旁路的结果，用于找回 invocation_id。

    取回（`read_slice`）要求模型**记得** id；可一旦历史被裁掉、或换了一轮对话，
    信封就没了，模型只剩「好像有个大结果」的印象。列表把这个洞补上：
    作用域与取回完全一致（同 Agent + 同会话），排序按发生时间倒序，
    每条只带定长 preview。

    租户隔离同样由 ORM 层保证：`ToolInvocation` 是 `TenantScoped`。
    """
    if agent_id is None:
        raise AppError(
            ErrorCode.TOOL_NOT_FOUND,
            "调用记录不存在",
            status_code=404,
        )

    try:
        wanted = int(limit or DEFAULT_ARTIFACT_LIST_LIMIT)
    except (TypeError, ValueError):
        wanted = DEFAULT_ARTIFACT_LIST_LIMIT
    wanted = max(1, min(wanted, MAX_ARTIFACT_LIST_LIMIT))

    query = select(ToolInvocation).where(
        ToolInvocation.agent_id == agent_id,
        ToolInvocation.conversation_id == conversation_id,
        ToolInvocation.offloaded.is_(True),
    )
    if tool_name:
        query = query.where(ToolInvocation.tool_name == tool_name)
    # 多取一条判断是否还有更早的结果，避免再查一次 count。
    rows = list(db.scalars(query.order_by(ToolInvocation.started_at.desc()).limit(wanted + 1)).all())
    truncated = len(rows) > wanted
    rows = rows[:wanted]

    items: list[dict[str, Any]] = []
    for row in rows:
        serialized = serialize_result(row.result)
        items.append(
            {
                "invocation_id": row.id,
                "tool_name": row.tool_name,
                "chars": row.result_chars if row.result_chars is not None else len(serialized or ""),
                "finished_at": _isoformat(row.finished_at),
                "preview": (serialized or "")[:ARTIFACT_LIST_PREVIEW_CHARS],
            }
        )

    return {
        "count": len(items),
        "truncated": truncated,
        "artifacts": items,
        "hint": (
            "preview 只用来判断该不该读。取全文调用 artifact.read(invocation_id, offset, limit)，"
            "按 eof 判断要不要继续翻。"
            if items
            else "本会话没有被旁路的结果：直接读原始工具返回或换一种查询方式，不要反复调用本工具。"
        ),
    }


def _isoformat(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def ensure_artifact_tools(db: Session) -> None:
    """确保平台内建的 `artifact.read` / `artifact.list` 在**当前租户**的工具注册表里。

    这是平台能力而不是用户注册的工具：注册表里没有它，网关的第一步
    （工具存在性校验）就会把调用挡掉。注册后仍然要过 schema、策略与审计。

    已存在就不动——管理员显式停用它（enabled=false）时不该被重新建回来。
    用 savepoint 包住插入：并发首次调用时唯一约束冲突不会毁掉外层事务。
    """
    for name, description, schema in (
        (ARTIFACT_READ_TOOL_NAME, ARTIFACT_READ_DESCRIPTION, ARTIFACT_READ_SCHEMA),
        (ARTIFACT_LIST_TOOL_NAME, ARTIFACT_LIST_DESCRIPTION, ARTIFACT_LIST_SCHEMA),
    ):
        existing = db.scalar(select(ToolDefinition).where(ToolDefinition.name == name))
        if existing is not None:
            continue
        try:
            with db.begin_nested():
                db.add(
                    ToolDefinition(
                        name=name,
                        description=description,
                        input_schema=schema,
                        output_schema=output_schema_for(name),
                        execution_type="builtin",
                        enabled=True,
                        # 只读：ask / plan 模式下也应当可见
                        read_only=True,
                        timeout_seconds=10.0,
                    )
                )
        except IntegrityError:
            # 并发下另一个请求已经建好了，这里直接用现成的
            logger.debug("%s already registered by another request", name)


def offload_span(tool_name: str, chars: int) -> None:
    """旁路发生时留一条 span，便于在链路里看到上下文被瘦身了。"""
    with span("tool.result.offload", **{"tool.name": tool_name}) as current:
        current.set_attribute("artifact.offloaded", True)
        current.set_attribute("artifact.chars", chars)


def artifact_read_spec() -> dict[str, Any]:
    """artifact.read 给模型看的工具规格。"""
    return {
        "type": "function",
        "function": {
            "name": ARTIFACT_READ_TOOL_NAME,
            "description": ARTIFACT_READ_DESCRIPTION,
            "parameters": ARTIFACT_READ_SCHEMA,
        },
    }


def artifact_list_spec() -> dict[str, Any]:
    """artifact.list 给模型看的工具规格。"""
    return {
        "type": "function",
        "function": {
            "name": ARTIFACT_LIST_TOOL_NAME,
            "description": ARTIFACT_LIST_DESCRIPTION,
            "parameters": ARTIFACT_LIST_SCHEMA,
        },
    }


def artifact_tool_specs() -> list[dict[str, Any]]:
    """旁路发生后要补进本轮请求的两个规格（读 + 找）。"""
    return [artifact_read_spec(), artifact_list_spec()]


def with_artifact_tools(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把两个旁路工具补进规格列表；已经在里面的不重复加。"""
    present = {(spec.get("function") or {}).get("name") for spec in specs}
    return [*specs, *(spec for spec in artifact_tool_specs() if spec["function"]["name"] not in present)]
