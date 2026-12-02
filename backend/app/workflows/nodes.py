"""节点执行器：六种节点各自「做什么」。

执行器只负责**一件事**——把一个节点跑出结果或明确失败。什么时候跑、跑几次、
失败了怎么办，全部由 `graph.py` 决定。这条分工是重试与续跑能写对的前提：
节点里一旦自己重试，外层就数不清尝试次数了。

## 为什么要复用 AgentRuntime / ToolGateway

节点不该有第二条执行路径。`agent` 节点调的是同一个 `AgentRuntime`（同样的上下文
拼装、同样的工具循环），`tool` 节点调的是同一个 `ToolGateway`（同样的
注册校验 → Schema → Policy → 审计）。工作流只是**编排**，不是绕过治理的后门。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.request_context import run_id_var
from app.core.tenancy import set_tenant
from app.models.entities import Agent, Conversation, Run, WorkflowExecution, now_utc
from app.workflows import dsl

logger = logging.getLogger(__name__)

PORT_DEFAULT = "out"
PORT_TRUE = "true"
PORT_FALSE = "false"


class NodeFailure(Exception):
    """节点失败。`code` 会落到执行记录上，方便前端分类。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ApprovalSuspend(Exception):
    """节点要求人工介入：执行器停下来，等 approve 再继续。"""

    def __init__(self, *, ask: str) -> None:
        super().__init__(ask)
        self.ask = ask


@dataclass(frozen=True)
class NodeResult:
    output: dict[str, Any]
    port: str = PORT_DEFAULT


class NodeExecutor:
    """一个有状态（带着 db 与执行记录）的节点运行器。"""

    def __init__(self, db: Session, execution: WorkflowExecution, spec: dsl.WorkflowSpec) -> None:
        self._db = db
        self._execution = execution
        self._spec = spec

    async def run(self, node: dsl.Node, scope: dict[str, Any]) -> NodeResult:
        if node.kind == "agent":
            return await self._run_agent(node, scope)
        if node.kind == "tool":
            return await self._run_tool(node, scope)
        if node.kind == "branch":
            decision = dsl.evaluate(str(node.get("when")), scope)
            return NodeResult(output={"result": decision}, port=PORT_TRUE if decision else PORT_FALSE)
        if node.kind == "approval":
            raise ApprovalSuspend(ask=str(dsl.resolve(node.get("ask"), scope)))
        if node.kind == "loop":
            return await self._run_loop(node, scope)
        return NodeResult(output=dsl.resolve(node.get("input") or {}, scope))

    # ------------------------------------------------------------------
    # agent
    # ------------------------------------------------------------------

    def _resolve_agent(self, reference: Any) -> Agent:
        reference = str(reference or "")
        agent = self._db.get(Agent, reference)
        if agent is None:
            agent = self._db.scalar(select(Agent).where(Agent.name == reference))
        if agent is None:
            raise NodeFailure("agent_not_found", f"工作流引用的 Agent 不存在：{reference}")
        return agent

    def _shared_conversation(self, node: dsl.Node, agent: Agent) -> Conversation | None:
        """`session: shared` 时，同一执行里的 Agent 节点共用一条会话。

        为什么要这个开关：默认每个节点独立开会话，节点之间只能靠 `{{node.text}}`
        传字符串。写「草稿 → 批评 → 改写」这类流程时，第二轮看不到第一轮的对话，
        模型也就没有「我刚写过什么」的上下文。

        但**不同 Agent 不共用**：会话绑定 agent_id，复用别人的会话会让运行时按
        错误的 Agent 拼上下文，所以 agent 变了就重开一条。
        """
        if str(node.get("session") or "own") != "shared":
            return None
        conversation_id = (self._execution.payload or {}).get("session_conversation_id")
        if not conversation_id:
            return None
        conversation = self._db.get(Conversation, str(conversation_id))
        if conversation is None or conversation.agent_id != agent.id:
            return None
        return conversation

    def _remember_shared(self, node: dsl.Node, conversation: Conversation) -> None:
        """把共用会话写进 payload 并立刻 flush。

        要 flush 而不是等外层提交：节点失败时外层会 rollback 掉这次的业务写入，
        但「这条会话已经存在」是既成事实——下一次重试应该接着说，而不是再开一条。
        """
        if str(node.get("session") or "own") != "shared":
            return
        self._execution.payload = {
            **(self._execution.payload or {}),
            "session_conversation_id": conversation.id,
        }
        self._db.flush()

    async def _run_agent(self, node: dsl.Node, scope: dict[str, Any]) -> NodeResult:
        from app.services.agent_runtime import AgentRuntime

        agent = self._resolve_agent(node.get("agent"))
        prompt = dsl.resolve(node.get("prompt"), scope)
        if not isinstance(prompt, str) or not prompt.strip():
            raise NodeFailure("node_input_invalid", f"节点 {node.id} 的 prompt 解析后为空")

        run_id = _node_run_id(self._execution.id, node.id)
        existing = self._db.get(Run, run_id)
        if existing is not None:
            # 节点成功会先写 node_state，再写完成；能走到这里说明上一次死在节点中间。
            raise NodeFailure(
                "node_interrupted",
                f"节点 {node.id} 的上一次运行 {run_id} 没有正常结束（{existing.status}）；"
                "重跑可能重复产生消息与费用，请人工确认",
            )

        conversation = self._shared_conversation(node, agent)
        if conversation is None:
            shared = str(node.get("session") or "own") == "shared"
            conversation = Conversation(
                agent_id=agent.id,
                title=(
                    f"工作流 {self._execution.id[:8]}（共用会话）"
                    if shared
                    else f"工作流 {self._execution.id[:8]} / {node.id}"
                ),
                created_at=now_utc(),
                updated_at=now_utc(),
            )
            self._db.add(conversation)
            self._db.flush()
            self._remember_shared(node, conversation)

        token = run_id_var.set(run_id)
        try:
            _, assistant = await AgentRuntime().respond(self._db, conversation, prompt)
        finally:
            run_id_var.reset(token)

        return NodeResult(
            output={
                "text": assistant.content,
                "conversation_id": conversation.id,
                "message_id": assistant.id,
                "agent_id": agent.id,
            }
        )

    # ------------------------------------------------------------------
    # tool
    # ------------------------------------------------------------------

    async def _run_tool(self, node: dsl.Node, scope: dict[str, Any]) -> NodeResult:
        from app.services.tooling.tool_gateway import ToolGateway

        tool_name = str(node.get("tool"))
        arguments = dsl.resolve(node.get("input") or {}, scope)
        if not isinstance(arguments, dict):
            raise NodeFailure("node_input_invalid", f"节点 {node.id} 的 input 必须是对象")

        agent_ref = node.get("agent")
        agent_id = self._resolve_agent(agent_ref).id if agent_ref else None
        outcome = await ToolGateway(self._db).invoke(
            run_id=_node_run_id(self._execution.id, node.id),
            tool_name=tool_name,
            arguments=arguments,
            agent_id=agent_id,
        )

        if outcome.status == "succeeded":
            result = outcome.result if isinstance(outcome.result, dict) else {}
            return NodeResult(output={"result": result, "invocation_id": outcome.invocation_id})
        if outcome.status == "pending_approval":
            # 工具级审批是「运行内」的暂停；工作流里应该显式用 approval 节点，
            # 否则续跑语义会落到 Run.checkpoint 上，两套机制互相打架。
            raise NodeFailure(
                "tool_requires_approval",
                f"工具 {tool_name} 需要审批；请在工作流里改用 approval 节点",
            )
        raise NodeFailure(
            outcome.error_code or "tool_failed",
            outcome.error_message or f"工具 {tool_name} 调用失败（{outcome.reason}）",
        )

    # ------------------------------------------------------------------
    # loop
    # ------------------------------------------------------------------

    async def _run_loop(self, node: dsl.Node, scope: dict[str, Any]) -> NodeResult:
        items = self._loop_items(node, scope)
        limit = int(node.get("max") or dsl.MAX_LOOP_ITERATIONS)
        step = dsl.Node(id=node.id, kind=str(node.get("step", {}).get("kind")), spec=node.get("step") or {})
        collected: list[dict[str, Any]] = []

        for index, item in enumerate(items[:limit]):
            iteration_scope = {**scope, "item": item, "index": index}
            if node.get("while") is not None and not dsl.evaluate(str(node.get("while")), iteration_scope):
                break
            result = await self.run(step, iteration_scope)
            collected.append(result.output)

        return NodeResult(
            output={"items": collected, "count": len(collected), "truncated": len(items) > limit}
        )

    def _loop_items(self, node: dsl.Node, scope: dict[str, Any]) -> list[Any]:
        if node.get("over") is not None:
            items = dsl.resolve(node.get("over"), scope)
            if isinstance(items, str):
                return list(items)
            if not isinstance(items, list | tuple):
                raise NodeFailure(
                    "node_input_invalid",
                    f"节点 {node.id} 的 over 解析后不是数组（{type(items).__name__}）",
                )
            return list(items)
        times = dsl.resolve(node.get("times"), scope)
        if not isinstance(times, int) or isinstance(times, bool) or times < 0:
            raise NodeFailure("node_input_invalid", f"节点 {node.id} 的 times 必须是非负整数")
        return list(range(times))


def _node_run_id(execution_id: str, node_id: str) -> str:
    """确定性的 run_id：续跑时能凭它判断「这个节点是不是已经跑过」。"""
    return f"wfx_{execution_id[:20]}_{node_id}"[:36]


def activate(execution: WorkflowExecution) -> None:
    """把执行记录切回当前租户上下文（续跑时由 graph 调用）。"""
    set_tenant(execution.tenant_id)
