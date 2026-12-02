"""节点图执行器：就绪判定、跳过传播、重试、审批挂起、原子提交。

## 执行模型：一个节点一次提交

`advance()` 最多推进**一个**节点，然后提交。这是整个设计的地基：

- 进程死在任意位置，DB 里最多丢「当前这一个节点」的半截副作用；
- 续跑从 `node_state` 里没跑完的那个节点继续，前面完成的节点不重跑；
- 后端（进程内 / Temporal）只需要「反复调 advance」，不需要懂图。

## 就绪 = 前驱全部有结论

一个节点什么时候能跑：所有入边的源节点都已在 `node_state` 里。没有前驱的是入口。
**并行和汇聚都不需要专门节点**：出两条边就是并行，进两条边就是等两个前驱。

## 跳过要传播

分支没走的那一支不是「不跑」而是「明确跳过」：只有把 skip 也写成结论，
下游的「前驱全部有结论」才成立，否则汇聚节点会永远等一个永远不会来的分支。
"""

from __future__ import annotations

import asyncio
import copy
import logging
import secrets
import time
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Workflow, WorkflowExecution, now_utc
from app.workflows import dsl, nodes
from app.workflows.execution import (
    KIND_AGENT_RUN,
    STATUS_PENDING,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    TERMINAL,
    _fail,
    _load,
)

logger = logging.getLogger(__name__)

KIND_WORKFLOW_RUN = "workflow_run"
STATUS_WAITING_APPROVAL = "waiting_approval"

# 这些失败重试没有意义：重试只会重复花钱或重复报同一个错
_NO_RETRY_CODES = frozenset(
    {
        "node_interrupted",
        "agent_not_found",
        "node_input_invalid",
        "tool_requires_approval",
        "script_disabled",
        "script_input_invalid",
        "script_input_too_large",
        "script_output_invalid",
        "script_output_too_large",
    }
)


# ---------------------------------------------------------------------------
# 创建与推进
# ---------------------------------------------------------------------------


def start(db: Session, workflow: Workflow, *, payload_input: dict[str, Any] | None = None) -> WorkflowExecution:
    """按工作流定义创建一次执行。DSL 快照在这里冻结。"""
    spec = dsl.load(workflow.spec)
    execution = WorkflowExecution(
        kind=KIND_WORKFLOW_RUN,
        status=STATUS_PENDING,
        step=0,
        workflow_id=workflow.id,
        payload={
            "input": payload_input or {},
            "spec": spec.to_dict(),
            "spec_version": workflow.version,
            "node_state": {},
            "skipped": [],
        },
        node_outputs={},
        attempts=0,
        created_at=now_utc(),
    )
    db.add(execution)
    db.flush()
    return execution


def advance(execution_id: str) -> dict[str, Any]:
    """推进一个节点并提交，返回 `{status, step, node}`。"""
    with _session() as session:
        execution = _load(session, execution_id)
        if execution.status in TERMINAL or execution.status == STATUS_WAITING_APPROVAL:
            return _result(execution)

        execution.attempts = (execution.attempts or 0) + 1
        execution.started_at = execution.started_at or now_utc()
        execution.status = STATUS_RUNNING

        try:
            picked = _advance_once(session, execution)
        except AppError as exc:
            session.rollback()
            execution = _load(session, execution_id)
            _fail(execution, exc.code, exc.message)
            session.commit()
            return _result(execution)
        except Exception as exc:  # noqa: BLE001 - 任何异常都要变成可读状态
            logger.exception("workflow node crashed", extra={"fields": {"execution_id": execution_id}})
            session.rollback()
            execution = _load(session, execution_id)
            _fail(execution, "node_crashed", f"{type(exc).__name__}: {exc}")
            session.commit()
            return _result(execution)

        if not picked:
            _finish(session, execution)
        session.commit()
        return _result(execution)


def _advance_once(session: Session, execution: WorkflowExecution) -> bool:
    """跑一个节点（或记一次跳过）。返回是否做了事。"""
    spec = dsl.load(execution.payload.get("spec") or {})
    state = _node_state(execution)

    while True:
        pick = _pick(spec, state)
        if pick is None:
            return False
        action, value = pick

        if action == "skip":
            # 跳过也要落一条结论，否则下游汇聚会永远等这一支
            state[value] = {"status": "skipped", "port": "out"}
            _store_state(execution, state)
            _bump_step(execution, state)
            continue

        node = value
        execution.current_node = node.id
        _store_state(execution, state)
        session.flush()

        scope = _scope(execution, spec, state)
        try:
            result = _run_with_retry(session, execution, spec, node, scope)
        except nodes.ApprovalSuspend as suspend:
            _suspend(execution, node, suspend)
            return True
        except nodes.NodeFailure as failure:
            state[node.id] = {"status": "failed", "port": "out", "error": failure.code}
            _store_state(execution, state)
            _fail(execution, failure.code, f"节点 {node.id}：{failure.message}")
            return True

        state[node.id] = {"status": "succeeded", "port": result.port}
        execution.node_outputs = {**(execution.node_outputs or {}), node.id: result.output}
        execution.current_node = None
        _store_state(execution, state)
        _bump_step(execution, state)
        return True


def _pick(spec: dsl.WorkflowSpec, state: dict[str, Any]) -> tuple[str, Any] | None:
    for node in spec.nodes:
        if node.id in state:
            continue
        preds = spec.predecessors(node.id)
        if any(edge.source not in state for edge in preds):
            continue
        if not preds:
            return ("run", node)
        if any(edge.matches(state[edge.source].get("port", "out")) for edge in preds):
            return ("run", node)
        return ("skip", node.id)
    return None


def _run_with_retry(
    session: Session,
    execution: WorkflowExecution,
    spec: dsl.WorkflowSpec,
    node: dsl.Node,
    scope: dict[str, Any],
) -> nodes.NodeResult:
    policy = node.get("retry") or {}
    max_attempts = int(policy.get("max") or 1) if isinstance(policy, dict) else 1
    max_attempts = max(1, min(max_attempts, 10))
    backoff = str(policy.get("backoff") or "none") if isinstance(policy, dict) else "none"

    executor = nodes.NodeExecutor(session, execution, spec)
    last: nodes.NodeFailure | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return asyncio.run(executor.run(node, scope))
        except nodes.ApprovalSuspend:
            raise
        except nodes.NodeFailure as failure:
            last = failure
            if failure.code in _NO_RETRY_CODES or attempt == max_attempts:
                raise
        except Exception as exc:  # noqa: BLE001 - 节点内部异常也要按重试策略处理
            last = nodes.NodeFailure("node_error", f"{type(exc).__name__}: {exc}")
            if attempt == max_attempts:
                raise last from exc
        _sleep(backoff, attempt)
    assert last is not None
    raise last


def _sleep(backoff: str, attempt: int) -> None:
    """退避等待。上限 1 秒：工作流不是长任务队列，重试只用来吸收瞬时抖动。"""
    if backoff == "none":
        return
    base = 0.05 * attempt if backoff == "linear" else 0.05 * (2 ** (attempt - 1))
    time.sleep(min(base, 1.0))


# ---------------------------------------------------------------------------
# 结束、挂起、审批
# ---------------------------------------------------------------------------


def _finish(session: Session, execution: WorkflowExecution) -> None:
    spec = dsl.load(execution.payload.get("spec") or {})
    state = _node_state(execution)
    scope = _scope(execution, spec, state)
    outputs = execution.node_outputs or {}

    if spec.output:
        execution.output = {"values": dsl.resolve(spec.output, scope), "nodes": outputs}
    else:
        terminals = [
            node.id for node in spec.nodes if not spec.outgoing(node.id) and node.id in outputs
        ]
        execution.output = {
            "nodes": outputs,
            "last": outputs.get(terminals[-1]) if terminals else None,
        }
    execution.status = STATUS_SUCCEEDED
    execution.current_node = None
    execution.finished_at = now_utc()


def _suspend(execution: WorkflowExecution, node: dsl.Node, suspend: nodes.ApprovalSuspend) -> None:
    payload = dict(execution.payload or {})
    payload["approval"] = {
        "node_id": node.id,
        "ask": suspend.ask,
        "token": secrets.token_urlsafe(12),
        "requested_at": datetime.now(UTC).isoformat(),
        # script 节点是「先审批、再执行」：批准后要重新跑这个节点，
        # 不能像 approval 节点那样直接标成 succeeded。
        "rerun": node.kind == "script",
    }
    execution.payload = payload
    execution.status = STATUS_WAITING_APPROVAL
    execution.started_at = execution.started_at or now_utc()


def approve(
    execution_id: str,
    *,
    approved: bool,
    actor: str,
    reason: str | None = None,
    token: str | None = None,
) -> dict[str, Any]:
    """批准/拒绝一个挂起的审批节点。

    `token` 是可选的：有它就能防止「一个审批卡片被另一个执行复用」；
    没传则只按执行 id 判定（服务端仍要求有写权限）。
    """
    with _session() as session:
        execution = _load(session, execution_id)
        if execution.status != STATUS_WAITING_APPROVAL:
            raise AppError(
                ErrorCode.CONFLICT,
                f"执行当前状态是 {execution.status}，没有待审批的节点",
                status_code=409,
            )
        approval = (execution.payload or {}).get("approval") or {}
        if token and approval.get("token") != token:
            raise AppError(ErrorCode.CONFLICT, "审批令牌不匹配", status_code=409)

        node_id = approval.get("node_id")
        state = _node_state(execution)
        if not node_id:
            raise AppError(ErrorCode.INTERNAL_ERROR, "执行记录里没有待审批节点", status_code=500)

        payload = dict(execution.payload or {})
        rerun = bool(approval.get("rerun"))
        payload.pop("approval", None)
        execution.payload = payload

        if not approved:
            state[str(node_id)] = {"status": "failed", "port": "out", "error": "approval_rejected"}
            _store_state(execution, state)
            _fail(execution, "approval_rejected", f"{actor} 拒绝了节点 {node_id}")
            session.commit()
            return _result(execution)

        if rerun:
            # 脚本节点：只记「这个节点已获批准」，不写 node_state，
            # 让 _pick 重新选中它并在执行器里真正跑一次。
            approved_nodes = list(payload.get("approved_nodes") or [])
            if str(node_id) not in approved_nodes:
                approved_nodes.append(str(node_id))
            execution.payload = {**payload, "approved_nodes": approved_nodes}
            execution.current_node = None
            execution.status = STATUS_RUNNING
            session.commit()
            return run_to_completion(execution_id)

        state[str(node_id)] = {"status": "succeeded", "port": "out"}
        execution.node_outputs = {
            **(execution.node_outputs or {}),
            str(node_id): {"approved_by": actor, "reason": reason, "at": datetime.now(UTC).isoformat()},
        }
        _store_state(execution, state)
        _bump_step(execution, state)
        execution.current_node = None
        execution.status = STATUS_RUNNING
        session.commit()

    return run_to_completion(execution_id)


def run_to_completion(execution_id: str, *, max_steps: int = 200) -> dict[str, Any]:
    result: dict[str, Any] = {"status": STATUS_PENDING, "step": 0, "node": None}
    for _ in range(max_steps):
        result = advance(execution_id)
        if result["status"] in TERMINAL or result["status"] == STATUS_WAITING_APPROVAL:
            break
    return result


def resume(execution_id: str) -> dict[str, Any]:
    with _session() as session:
        execution = _load(session, execution_id)
        if execution.status in TERMINAL or execution.status == STATUS_WAITING_APPROVAL:
            return _result(execution)
    return run_to_completion(execution_id)


# ---------------------------------------------------------------------------
# 状态读写
# ---------------------------------------------------------------------------


def _session():
    # 独立导入，避免 graph → execution → graph 的模块级环
    from app.db.session import SessionLocal

    return SessionLocal()


def _node_state(execution: WorkflowExecution) -> dict[str, Any]:
    """取一份**拷贝**。

    JSON 列没有变更追踪，如果直接把 `payload["node_state"]` 的引用交给调用方，
    后面 `state[node] = ...` 就是在原地改已经写进 payload 的那个 dict——
    SQLAlchemy 拿不到变更，节点进度会静默丢失（表现为执行永远停在第一步）。
    """
    state = (execution.payload or {}).get("node_state")
    return copy.deepcopy(state) if isinstance(state, dict) else {}


def _store_state(execution: WorkflowExecution, state: dict[str, Any]) -> None:
    execution.payload = {**(execution.payload or {}), "node_state": copy.deepcopy(state)}


def _bump_step(execution: WorkflowExecution, state: dict[str, Any]) -> None:
    execution.step = len(state)


def _scope(
    execution: WorkflowExecution, spec: dsl.WorkflowSpec, state: dict[str, Any]
) -> dict[str, Any]:
    outputs = execution.node_outputs or {}
    return {
        "input": (execution.payload or {}).get("input") or {},
        # 简写：{{fetch.text}} 等价于 {{nodes.fetch.text}}
        **{node_id: value for node_id, value in outputs.items() if node_id not in ("input", "nodes")},
        "nodes": outputs,
        "execution": {"id": execution.id, "attempts": execution.attempts},
        "state": state,
    }


def _result(execution: WorkflowExecution) -> dict[str, Any]:
    return {
        "status": execution.status,
        "step": execution.step,
        "node": execution.current_node,
    }


__all__ = [
    "KIND_AGENT_RUN",
    "KIND_WORKFLOW_RUN",
    "STATUS_WAITING_APPROVAL",
    "advance",
    "approve",
    "resume",
    "run_to_completion",
    "start",
]
