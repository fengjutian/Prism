"""斜杠命令：命令目录、解析，以及**只读**命令的执行。

为什么要有这一层：

- 命令是**平台能力**，不是某个界面的私有功能。目录放在服务端，
  前端、webhook 通道、将来的 CLI 读同一份，不会各自漂移。
- 每条命令都标了 `action`：`client` 的在浏览器里就地执行（不发请求），
  `server` 的要回服务端取数据。分清这两者，用户才知道一条命令
  会不会联网、会不会花钱。
- 服务端只执行**只读**命令。改状态的命令（新建会话、切模式）走既有的
  REST 接口，斜杠命令只是它们的另一个入口——不另开一条写路径，
  免得同一件事出现两套语义。
- 服务端命令**不调模型**，因此不产生 token 消耗。凡是要调模型的命令
  （比如压缩历史）都不在这份目录里，见 docs/features/conversations/slash-commands.md §5。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Agent, Conversation, Message, Run
from app.services.memory_store.library import LibraryStore


@dataclass(frozen=True)
class SlashCommand:
    """一条斜杠命令的元信息。"""

    name: str
    usage: str
    description: str
    category: str
    # "client"：浏览器里就地执行；"server"：回服务端取数据。
    action: str
    # client 侧的动作名（前端按它分发）；server 侧的处理函数名。
    handler: str
    aliases: tuple[str, ...] = ()
    # 会写数据或花钱的命令要求 write:agents（例如 /compact 会调一次模型）。
    write: bool = False

    @property
    def command(self) -> str:
        return f"/{self.name}"


CATEGORY_ORDER = ("core", "session", "system")

CATALOG: tuple[SlashCommand, ...] = (
    SlashCommand(
        name="help",
        usage="/help",
        description="列出全部可用命令",
        category="core",
        action="client",
        handler="help",
    ),
    SlashCommand(
        name="new",
        usage="/new",
        description="新建一个会话",
        category="core",
        action="client",
        handler="new_chat",
    ),
    SlashCommand(
        name="mode",
        usage="/mode <ask|plan|craft>",
        description="切换当前会话的模式",
        category="core",
        action="client",
        handler="switch_mode",
        aliases=("ask", "plan", "craft"),
    ),
    SlashCommand(
        name="agent",
        usage="/agent",
        description="打开 Agent 管理",
        category="core",
        action="client",
        handler="goto_agents",
    ),
    SlashCommand(
        name="skills",
        usage="/skills",
        description="打开技能管理",
        category="core",
        action="client",
        handler="goto_skills",
    ),
    SlashCommand(
        name="audit",
        usage="/audit",
        description="打开审计视图",
        category="core",
        action="client",
        handler="goto_audit",
    ),
    SlashCommand(
        name="usage",
        usage="/usage",
        description="打开用量报表",
        category="core",
        action="client",
        handler="goto_usage",
    ),
    SlashCommand(
        name="memory",
        usage="/memory",
        description="列出当前 Agent 的长期记忆",
        category="system",
        action="server",
        handler="memory",
    ),
    SlashCommand(
        name="status",
        usage="/status",
        description="查看当前会话与最近一次运行的状态",
        category="system",
        action="server",
        handler="status",
    ),
    SlashCommand(
        name="compact",
        usage="/compact",
        description="立即压缩当前会话历史（会调用一次模型）",
        category="system",
        action="server",
        handler="compact",
        write=True,
    ),
)

_BY_NAME: dict[str, SlashCommand] = {}
for _spec in CATALOG:
    _BY_NAME[_spec.name] = _spec
    for _alias in _spec.aliases:
        _BY_NAME[_alias] = _spec


def spec_for(name: str) -> SlashCommand | None:
    """按名字或别名取命令。带不带前导斜杠都行。"""
    return _BY_NAME.get(name.strip().lstrip("/").lower())


def list_specs() -> list[SlashCommand]:
    """按分类顺序返回目录（别名不重复列出）。"""
    return list(CATALOG)


def parse(text: str) -> tuple[SlashCommand | None, str]:
    """把一行输入解析成 (命令, 参数)。

    **不认识就当普通消息**（返回 `(None, "")`）。命令不能吃掉用户的输入：
    打一个 `/usr/bin/env` 或者打错一个 `/hepl`，都不该让消息凭空消失。
    """
    stripped = text.strip()
    if not stripped.startswith("/"):
        return None, ""
    head, _, rest = stripped.partition(" ")
    spec = spec_for(head)
    if spec is None:
        return None, ""
    return spec, rest.strip()


def is_command(text: str) -> bool:
    spec, _ = parse(text)
    return spec is not None


# ---------------------------------------------------------------------------
# 服务端命令的执行
# ---------------------------------------------------------------------------


def _format_time(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _execute_memory(db: Session, conversation: Conversation) -> tuple[str, str, dict]:
    """列出这个 Agent 能用上的长期记忆。

    范围与运行时注入一致：**Agent 级 + 租户级**（`agent_id` 为空）。
    少列租户级记忆会让人以为「模型根本没记住这条」。
    """
    agent = db.get(Agent, conversation.agent_id)
    if agent is None:
        return "长期记忆", "这个 Agent 现在没有长期记忆。", {"memories": []}
    items, _ = LibraryStore(db, agent.tenant_id).list_memories(
        agent_id=conversation.agent_id, limit=20, include_shared=True
    )

    if not items:
        return "长期记忆", "这个 Agent 现在没有长期记忆。", {"memories": []}

    lines = [f"共 {len(items)} 条（最多列 20 条）："]
    payload = []
    for item in items:
        scope = "租户" if item.agent_id is None else "Agent"
        tags = "、".join(item.tags) if item.tags else ""
        lines.append(f"· [{scope}] {item.content}" + (f"　（{tags}）" if tags else ""))
        payload.append(
            {
                "id": item.id,
                "content": item.content,
                "scope": scope,
                "tags": list(item.tags),
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
        )
    return "长期记忆", "\n".join(lines), {"memories": payload}


def _execute_status(db: Session, conversation: Conversation) -> tuple[str, str, dict]:
    """当前会话 + 最近一次运行的概况。

    token 那一栏要**如实区分「没上报」和「上报为 0」**：
    模型没报 token 时是 None，不是 0。写成 0 就是把「不知道」说成「没用」。
    """
    agent = db.get(Agent, conversation.agent_id)
    message_count = (
        db.scalar(select(func.count()).select_from(Message).where(Message.conversation_id == conversation.id)) or 0
    )
    last_run = db.scalars(
        select(Run).where(Run.conversation_id == conversation.id).order_by(Run.started_at.desc()).limit(1)
    ).first()

    summary_text = f"有（{conversation.summary_message_count or 0} 条已被覆盖）" if conversation.summary else "无"
    # 会话级模型覆盖优先：/status 要回答的是「这个会话现在用的谁」
    model = conversation.model or (agent.model if agent else None)
    lines = [
        f"会话：{conversation.title}",
        f"模式：{conversation.mode}",
        f"Agent：{agent.name if agent else '（已删除）'}（{model or '—'}）",
        f"消息条数：{message_count}",
        f"摘要：{summary_text}",
    ]
    data: dict = {
        "conversation_id": conversation.id,
        "title": conversation.title,
        "mode": conversation.mode,
        "agent_name": agent.name if agent else None,
        "model": model,
        "message_count": message_count,
        "summary_message_count": conversation.summary_message_count or 0,
        "run": None,
    }

    if last_run is None:
        lines.append("最近一次运行：还没有运行过")
    else:
        duration = None
        if last_run.started_at and last_run.finished_at:
            started = last_run.started_at
            finished = last_run.finished_at
            if started.tzinfo is None:
                started = started.replace(tzinfo=UTC)
            if finished.tzinfo is None:
                finished = finished.replace(tzinfo=UTC)
            duration = int((finished - started).total_seconds() * 1000)
        # 没上报就是没上报，不写 0
        prompt_tokens = last_run.prompt_tokens
        completion_tokens = last_run.completion_tokens
        token_text = (
            "未上报"
            if prompt_tokens is None and completion_tokens is None
            else f"输入 {prompt_tokens or 0} / 输出 {completion_tokens or 0}"
        )
        lines.append(
            f"最近一次运行：{last_run.status}"
            f"（{last_run.model or '—'}，"
            f"{_format_time(last_run.started_at)} 开始"
            + (f"，耗时 {duration} ms" if duration is not None else "")
            + f"，token {token_text}）"
        )
        if last_run.error_code:
            lines.append(f"错误：{last_run.error_code} {last_run.error_message or ''}".rstrip())
        data["run"] = {
            "run_id": last_run.id,
            "status": last_run.status,
            "model": last_run.model,
            "started_at": last_run.started_at.isoformat() if last_run.started_at else None,
            "duration_ms": duration,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "error_code": last_run.error_code,
        }

    return "会话状态", "\n".join(lines), data


async def _execute_compact(db: Session, conversation: Conversation) -> tuple[str, str, dict]:
    """手动压缩：把「最近 keep 条之外」的历史整体压成摘要。

    与自动摘要的区别只有触发方式：这里不看预算比例，用户打命令就要压。
    仍然走网关（配额、熔断、兜底都生效），不会绕开计量。
    """
    from app.core import runtime_config
    from app.core.config import settings
    from app.core.request_context import principal_key_id_var
    from app.services.agents.agent_runtime import build_run_gateway
    from app.services.conversations.context import ChatMessage
    from app.services.conversations.summarizer import summarize_history

    agent = db.get(Agent, conversation.agent_id)
    if agent is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "会话所属的 Agent 已删除，无法压缩",
            status_code=404,
        )
    rows = db.scalars(
        select(Message).where(Message.conversation_id == conversation.id).order_by(Message.created_at, Message.id)
    ).all()
    keep = max(0, runtime_config.get_setting("context_summary_keep_messages"))
    already = conversation.summary_message_count or 0
    cut = max(0, len(rows) - keep)
    before = sum(len(row.content or "") for row in rows)
    summary = conversation.summary or ""

    if cut <= already:
        return (
            "会话压缩",
            "没有新的历史可以压缩。",
            {
                "compressed": False,
                "before_chars": before,
                "after_chars": before,
                "saved_chars": 0,
                "covered_messages": already,
                "remaining_messages": max(0, len(rows) - already),
                "summary_chars": len(summary),
                "model": conversation.model or agent.model,
            },
        )

    history = [ChatMessage(role=row.role, content=row.content or "") for row in rows]
    gateway = build_run_gateway(
        db,
        run_id=f"slash-compact-{uuid4().hex}",
        agent_id=agent.id,
        key_id=principal_key_id_var.get(),
    )
    summary = await summarize_history(
        gateway,
        model=conversation.model or agent.model,
        messages=history[already:cut],
        previous_summary=conversation.summary,
        max_chars=settings.context_summary_max_chars,
    )
    conversation.summary = summary
    conversation.summary_message_count = cut
    db.flush()

    after = len(summary) + sum(len(row.content or "") for row in rows[cut:])
    saved = max(0, before - after)
    content = (
        f"已压缩 {cut - already} 条历史（累计覆盖 {cut}/{len(rows)} 条）。\n"
        f"摘要 {len(summary)} 字符，估算占用 {before} → {after} 字符（省 {saved}）。"
    )
    return (
        "会话压缩",
        content,
        {
            "compressed": True,
            "before_chars": before,
            "after_chars": after,
            "saved_chars": saved,
            "covered_messages": cut,
            "remaining_messages": len(rows) - cut,
            "summary_chars": len(summary),
            "model": conversation.model or agent.model,
        },
    )


_SlashResult = tuple[str, str, dict]
_SERVER_HANDLERS: dict[str, Callable[[Session, Conversation], _SlashResult | Awaitable[_SlashResult]]] = {
    "memory": _execute_memory,
    "status": _execute_status,
    "compact": _execute_compact,
}


async def execute_server_command(
    db: Session,
    spec: SlashCommand,
    *,
    conversation_id: str | None,
    args: str,
) -> tuple[str, str, dict | None]:
    """执行一条服务端命令，返回 (标题, 正文, 结构化数据)。

    只接受 `action == "server"` 的命令——客户端命令走前端的既有接口，
    不在这里另开一条写路径。
    """
    if spec.action != "server":
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"命令 {spec.command} 在前端执行，不需要回服务端",
            status_code=422,
            details={"command": spec.name, "action": spec.action},
        )

    handler = _SERVER_HANDLERS.get(spec.handler)
    if handler is None:  # pragma: no cover - 目录与服务端处理函数必须对齐
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"命令 {spec.command} 没有对应的服务端实现",
            status_code=500,
        )

    if not conversation_id:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"命令 {spec.command} 需要先打开一个会话",
            status_code=422,
            details={"command": spec.name},
        )

    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "会话不存在",
            status_code=404,
        )

    result = handler(db, conversation)
    if isinstance(result, tuple):
        return result
    return await result
