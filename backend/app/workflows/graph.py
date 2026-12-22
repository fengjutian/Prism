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
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.telemetry import record_runtime_event
from app.db.tenancy import INCLUDE_ALL_TENANTS
from app.models.base import now_utc
from app.models.workflow import (
    Workflow,
    WorkflowCancellationRequest,
    WorkflowExecution,
    WorkflowNodeClaim,
    WorkflowNodeResult,
    WorkflowOutboxEvent,
)
from app.services.operations.leader_lease import leader_lease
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
STATUS_WAITING_FORM = "waiting_form"
STATUS_WAITING_DELAY = "waiting_delay"
STATUS_WAITING_SUBFLOW = "waiting_subflow"
STATUS_WAITING_INTERACTION = "waiting_interaction"
SUSPENDED = (
    STATUS_WAITING_APPROVAL,
    STATUS_WAITING_FORM,
    STATUS_WAITING_DELAY,
    STATUS_WAITING_SUBFLOW,
    STATUS_WAITING_INTERACTION,
)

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
        "delay_too_long",
        "delay_time_invalid",
        "subflow_not_found",
        "subflow_cycle",
        "subflow_too_deep",
        "http_blocked",
        "http_unresolvable",
    }
)


def _emit_outbox(
    session: Session,
    execution: WorkflowExecution,
    event_type: str,
    *,
    node_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    session.add(
        WorkflowOutboxEvent(
            tenant_id=execution.tenant_id,
            execution_id=execution.id,
            node_id=node_id,
            event_type=event_type,
            payload=payload or {},
            status="pending",
        )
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
            # 子流程：链用于环路检测，depth 用于嵌套上限。
            "subflow_chain": [workflow.id],
            "subflow_depth": 0,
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
        if execution.status in TERMINAL or execution.status in SUSPENDED:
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
        except Exception as exc:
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
            return any(item.get("status") == "running" for item in state.values())
        action, value = pick

        if action == "skip":
            # 跳过也要落一条结论，否则下游汇聚会永远等这一支
            state[value] = {"status": "skipped", "port": "out"}
            _store_state(execution, state)
            _bump_step(execution, state)
            if session.get(WorkflowNodeResult, (execution.id, value)) is None:
                session.add(
                    WorkflowNodeResult(
                        execution_id=execution.id,
                        node_id=value,
                        idempotency_key=f"workflow-node:{execution.id}:{value}",
                        tenant_id=execution.tenant_id,
                        fence=0,
                        status="skipped",
                        port="out",
                        output={},
                    )
                )
            continue

        node = value
        execution.current_node = node.id
        _store_state(execution, state)
        session.flush()

        scope = _scope(execution, spec, state)
        persisted = session.get(WorkflowNodeResult, (execution.id, node.id))
        try:
            result = (
                nodes.NodeResult(output=dict(persisted.output or {}), port=persisted.port)
                if persisted is not None and persisted.status == "succeeded"
                else _run_with_retry(session, execution, spec, node, scope)
            )
        except nodes.ApprovalSuspend as suspend:
            _suspend(execution, node, suspend)
            _emit_outbox(
                session, execution, "workflow.node.waiting", node_id=node.id, payload={"kind": "approval"}
            )
            return True
        except nodes.FormSuspend as suspend:
            _suspend_form(execution, node, suspend)
            _emit_outbox(session, execution, "workflow.node.waiting", node_id=node.id, payload={"kind": "form"})
            return True
        except nodes.DelaySuspend as suspend:
            _suspend_delay(execution, node, suspend)
            _emit_outbox(session, execution, "workflow.node.waiting", node_id=node.id, payload={"kind": "delay"})
            return True
        except nodes.SubflowSuspend as suspend:
            _suspend_subflow(execution, node, suspend)
            _emit_outbox(session, execution, "workflow.node.waiting", node_id=node.id, payload={"kind": "subflow"})
            return True
        except nodes.NodeFailure as failure:
            state[node.id] = {"status": "failed", "port": "out", "error": failure.code}
            _store_state(execution, state)
            _fail(execution, failure.code, f"节点 {node.id}：{failure.message}")
            _emit_outbox(
                session,
                execution,
                "workflow.node.failed",
                node_id=node.id,
                payload={"error_code": failure.code},
            )
            if persisted is None:
                session.add(
                    WorkflowNodeResult(
                        execution_id=execution.id,
                        node_id=node.id,
                        idempotency_key=f"workflow-node:{execution.id}:{node.id}",
                        tenant_id=execution.tenant_id,
                        fence=0,
                        status="failed",
                        port="out",
                        output={"error_code": failure.code},
                    )
                )
            return True

        if persisted is None:
            session.add(
                WorkflowNodeResult(
                    execution_id=execution.id,
                    node_id=node.id,
                    idempotency_key=f"workflow-node:{execution.id}:{node.id}",
                    tenant_id=execution.tenant_id,
                    fence=0,
                    status="succeeded",
                    port=result.port,
                    output=result.output,
                )
            )
        state[node.id] = {"status": "succeeded", "port": result.port}
        execution.node_outputs = {**(execution.node_outputs or {}), node.id: result.output}
        execution.current_node = None
        _store_state(execution, state)
        _bump_step(execution, state)
        _emit_outbox(session, execution, "workflow.node.succeeded", node_id=node.id)
        return True


def _pick(spec: dsl.WorkflowSpec, state: dict[str, Any]) -> tuple[str, Any] | None:
    for node in spec.nodes:
        if node.id in state:
            continue
        preds = spec.predecessors(node.id)
        if not preds:
            return ("run", node)
        concluded = [
            edge
            for edge in preds
            if state.get(edge.source, {}).get("status")
            in {"succeeded", "failed", "skipped", "cancelled", "cancel_failed"}
        ]
        matched = [edge for edge in concluded if edge.matches(state[edge.source].get("port", "out"))]
        if node.get("join", "all") == "any" and matched:
            return ("run", node)
        if len(concluded) < len(preds):
            continue
        if matched:
            return ("run", node)
        return ("skip", node.id)
    return None


_PARALLEL_SAFE_KINDS = frozenset(
    {"agent", "tool", "branch", "noop", "script", "http", "loop", "approval", "form", "delay", "subflow"}
)


@dataclass(frozen=True)
class _ParallelWait:
    kind: str
    payload: dict[str, Any]


def _parallel_candidates(
    spec: dsl.WorkflowSpec,
    state: dict[str, Any],
    approved_nodes: set[str] | None = None,
) -> list[dsl.Node]:
    candidates: list[dsl.Node] = []
    for node in spec.nodes:
        current = state.get(node.id)
        if current and current.get("status") == "running":
            candidates.append(node)
            continue
        if current or node.kind not in _PARALLEL_SAFE_KINDS:
            continue
        if (
            node.kind == "script"
            and settings.workflow_script_require_approval
            and node.id not in (approved_nodes or set())
        ):
            continue
        if node.kind == "agent" and str(node.get("session") or "own") == "shared":
            continue
        preds = spec.predecessors(node.id)
        concluded = [
            edge
            for edge in preds
            if state.get(edge.source, {}).get("status")
            in {"succeeded", "failed", "skipped", "cancelled", "cancel_failed"}
        ]
        matched = [edge for edge in concluded if edge.matches(state[edge.source].get("port", "out"))]
        ready = (
            not preds
            or (node.get("join", "all") == "any" and bool(matched))
            or (len(concluded) == len(preds) and bool(matched))
        )
        if ready:
            candidates.append(node)
    return candidates


def _cancel_join_any_siblings(spec: dsl.WorkflowSpec, state: dict[str, Any], candidates: list[dsl.Node]) -> None:
    """Persist cancellation for unfinished direct branches once a join:any has a winner."""
    candidate_ids = {node.id for node in candidates}
    for node in candidates:
        if node.get("join", "all") != "any":
            continue
        preds = spec.predecessors(node.id)
        matched = [
            edge
            for edge in preds
            if state.get(edge.source, {}).get("status") in {"succeeded", "failed", "skipped"}
            and edge.matches(state[edge.source].get("port", "out"))
        ]
        if not matched:
            continue
        winner = matched[0].source
        for edge in preds:
            if edge.source == winner:
                continue
            current = state.get(edge.source)
            if edge.source in candidate_ids or not current or current.get("status") == "running":
                state[edge.source] = {
                    "status": "cancelled",
                    "port": "out",
                    "reason": "join_any_short_circuit",
                    "winner": winner,
                }


def _claim_is_cancelled(execution_id: str, node_id: str, owner: str, fence: int) -> bool:
    with _session() as session:
        claim = session.get(WorkflowNodeClaim, (execution_id, node_id))
        return bool(claim is None or claim.owner != owner or claim.fence != fence or claim.cancel_requested)


def _execute_parallel_node(
    execution_id: str,
    node_id: str,
    scope: dict[str, Any],
) -> nodes.NodeResult | _ParallelWait:
    claim_context = scope.pop("_workflow_claim", {})
    owner = str(claim_context.get("owner") or "")
    fence = int(claim_context.get("fence") or 0)
    with _session() as session:
        execution = _load(session, execution_id)
        spec = dsl.load(execution.payload.get("spec") or {})
        node = spec.by_id[node_id]
        persisted = session.get(WorkflowNodeResult, (execution_id, node_id))
        if persisted is not None and persisted.status == "succeeded":
            return nodes.NodeResult(output=dict(persisted.output or {}), port=persisted.port)
        try:
            result = _run_with_retry(
                session,
                execution,
                spec,
                node,
                scope,
                cancellation_requested=lambda: _claim_is_cancelled(execution_id, node_id, owner, fence),
            )
        except nodes.ApprovalSuspend as suspend:
            return _ParallelWait("approval", {"ask": suspend.ask, "rerun": False})
        except nodes.FormSuspend as suspend:
            return _ParallelWait("form", {"ask": suspend.ask, "fields": suspend.fields})
        except nodes.DelaySuspend as suspend:
            return _ParallelWait("delay", {"resume_at": suspend.resume_at.isoformat()})
        except nodes.SubflowSuspend as suspend:
            return _ParallelWait(
                "subflow",
                {"workflow": suspend.workflow, "input": suspend.input, "child_execution_id": None},
            )
        if _claim_is_cancelled(execution_id, node_id, owner, fence):
            raise nodes.NodeCancelled()
        claim = session.scalar(
            select(WorkflowNodeClaim)
            .where(
                WorkflowNodeClaim.execution_id == execution_id,
                WorkflowNodeClaim.node_id == node_id,
            )
            .with_for_update()
        )
        if claim is None or claim.owner != owner or claim.fence != fence or claim.cancel_requested:
            session.rollback()
            raise nodes.NodeCancelled()
        session.add(
            WorkflowNodeResult(
                execution_id=execution_id,
                node_id=node_id,
                idempotency_key=f"workflow-node:{execution_id}:{node_id}",
                tenant_id=execution.tenant_id,
                fence=fence,
                status="succeeded",
                port=result.port,
                output=result.output,
            )
        )
        session.commit()
        return result


def _claim_node(execution: WorkflowExecution, node_id: str, owner: str) -> tuple[datetime, int] | None:
    """Acquire or take over an expired node lease using one database statement."""
    now = now_utc()
    expires = now + timedelta(seconds=max(5.0, settings.workflow_node_lease_seconds))
    with _session() as session:
        changed = session.execute(
            update(WorkflowNodeClaim)
            .where(
                WorkflowNodeClaim.execution_id == execution.id,
                WorkflowNodeClaim.node_id == node_id,
                or_(
                    WorkflowNodeClaim.owner == owner,
                    WorkflowNodeClaim.lease_expires_at <= now,
                ),
            )
            .values(
                owner=owner,
                fence=WorkflowNodeClaim.fence + 1,
                cancel_requested=False,
                lease_expires_at=expires,
                heartbeat_at=now,
            )
        ).rowcount
        if changed:
            fence = session.scalar(
                select(WorkflowNodeClaim.fence).where(
                    WorkflowNodeClaim.execution_id == execution.id,
                    WorkflowNodeClaim.node_id == node_id,
                    WorkflowNodeClaim.owner == owner,
                )
            )
            session.commit()
            return (expires, int(fence or 0))
        session.add(
            WorkflowNodeClaim(
                execution_id=execution.id,
                node_id=node_id,
                owner=owner,
                fence=1,
                cancel_requested=False,
                tenant_id=execution.tenant_id,
                lease_expires_at=expires,
                heartbeat_at=now,
            )
        )
        try:
            session.commit()
            return (expires, 1)
        except IntegrityError:
            session.rollback()
            return None


def _heartbeat_nodes(execution_id: str, node_ids: list[str], owner: str) -> None:
    now = now_utc()
    expires = now + timedelta(seconds=max(5.0, settings.workflow_node_lease_seconds))
    with _session() as session:
        session.execute(
            update(WorkflowNodeClaim)
            .where(
                WorkflowNodeClaim.execution_id == execution_id,
                WorkflowNodeClaim.node_id.in_(node_ids),
                WorkflowNodeClaim.owner == owner,
            )
            .values(lease_expires_at=expires, heartbeat_at=now)
        )
        session.commit()


def _release_nodes(execution_id: str, node_ids: list[str], owner: str) -> None:
    with _session() as session:
        session.execute(
            update(WorkflowNodeClaim)
            .where(
                WorkflowNodeClaim.execution_id == execution_id,
                WorkflowNodeClaim.node_id.in_(node_ids),
                WorkflowNodeClaim.owner == owner,
            )
            .values(owner="", lease_expires_at=now_utc(), heartbeat_at=now_utc())
        )
        session.commit()


def _request_cancel_nodes(execution_id: str, node_ids: list[str], owner: str) -> None:
    if not node_ids:
        return
    with _session() as session:
        execution = _load(session, execution_id)
        claims = list(
            session.scalars(
                select(WorkflowNodeClaim).where(
                    WorkflowNodeClaim.execution_id == execution_id,
                    WorkflowNodeClaim.node_id.in_(node_ids),
                    WorkflowNodeClaim.owner == owner,
                )
            ).all()
        )
        for claim in claims:
            claim.cancel_requested = True
            key = f"join-any:{execution_id}:{claim.node_id}:{claim.fence}"
            existing = session.scalar(
                select(WorkflowCancellationRequest).where(
                    WorkflowCancellationRequest.idempotency_key == key
                )
            )
            if existing is None:
                session.add(
                    WorkflowCancellationRequest(
                        tenant_id=execution.tenant_id,
                        execution_id=execution_id,
                        node_id=claim.node_id,
                        idempotency_key=key,
                        status="cancel_requested",
                        attempts=1,
                        external_job_id=f"workflow-node:{execution_id}:{claim.node_id}",
                        reason="join_any_short_circuit",
                        deadline_at=now_utc()
                        + timedelta(seconds=max(1.0, settings.workflow_cancel_timeout_seconds)),
                    )
                )
        session.commit()


def _finish_cancellation_requests(
    session: Session,
    execution_id: str,
    node_id: str,
    status: str,
    *,
    error: str | None = None,
) -> None:
    requests = session.scalars(
        select(WorkflowCancellationRequest).where(
            WorkflowCancellationRequest.execution_id == execution_id,
            WorkflowCancellationRequest.node_id == node_id,
            WorkflowCancellationRequest.status == "cancel_requested",
        )
    ).all()
    for request in requests:
        request.status = status
        request.last_error = error
        request.finished_at = now_utc()


def request_node_cancellation(
    execution_id: str,
    node_id: str,
    *,
    idempotency_key: str | None = None,
    reason: str | None = None,
    timeout_seconds: float | None = None,
) -> WorkflowCancellationRequest:
    """Persist and apply an idempotent cancellation request."""
    with _session() as session:
        execution = _load(session, execution_id)
        spec = dsl.load(execution.payload.get("spec") or {})
        node = spec.by_id.get(node_id)
        if node is None:
            raise AppError(ErrorCode.NOT_FOUND, f"node {node_id} not found", status_code=404)
        default_cancellable = node.kind in {"agent", "branch", "noop", "loop", "delay", "subflow"}
        if not bool(node.get("cancellable", default_cancellable)):
            raise AppError(
                ErrorCode.CONFLICT,
                f"node {node_id} is not cancellable because it may have external side effects",
                status_code=409,
            )
        claim = session.get(WorkflowNodeClaim, (execution_id, node_id))
        key = idempotency_key or f"cancel:{execution_id}:{node_id}:{claim.fence if claim else 0}"
        existing = session.scalar(
            select(WorkflowCancellationRequest).where(
                WorkflowCancellationRequest.idempotency_key == key
            )
        )
        if existing is not None and (
            existing.execution_id != execution_id or existing.node_id != node_id
        ):
            raise AppError(
                ErrorCode.CONFLICT,
                "cancellation idempotency key is already bound to another node",
                status_code=409,
            )
        if existing is not None and existing.status != "cancel_failed":
            return existing
        deadline = now_utc() + timedelta(
            seconds=max(1.0, timeout_seconds or settings.workflow_cancel_timeout_seconds)
        )
        if existing is None:
            request = WorkflowCancellationRequest(
                tenant_id=execution.tenant_id,
                execution_id=execution_id,
                node_id=node_id,
                idempotency_key=key,
                status="cancel_requested",
                attempts=1,
                external_job_id=f"workflow-node:{execution_id}:{node_id}",
                reason=reason,
                deadline_at=deadline,
            )
            session.add(request)
        else:
            request = existing
            request.status = "cancel_requested"
            request.attempts += 1
            request.reason = reason or request.reason
            request.last_error = None
            request.deadline_at = deadline
            request.finished_at = None
        session.flush()
        if claim is not None and claim.owner:
            claim.cancel_requested = True
        else:
            state = _node_state(execution)
            current = state.get(node_id) or {}
            execution_payload = dict(execution.payload or {})
            waits = dict(execution_payload.get("waits") or {})
            wait = dict(waits.get(node_id) or {})
            legacy_key = next(
                (
                    key
                    for key in ("approval", "form", "delay", "subflow")
                    if (execution_payload.get(key) or {}).get("node_id") == node_id
                ),
                None,
            )
            if current.get("status", "").startswith("waiting_") or wait or legacy_key:
                waits.pop(node_id, None)
                if legacy_key:
                    wait = dict(execution_payload.pop(legacy_key) or {})
                child_id = wait.get("child_execution_id")
                if child_id:
                    child = session.get(WorkflowExecution, str(child_id))
                    if child is not None and child.status not in TERMINAL:
                        _fail(child, "node_cancelled", f"cancelled by parent node {node_id}")
                execution_payload["waits"] = waits
                execution.payload = execution_payload
                state[node_id] = {"status": "cancelled", "port": "out", "reason": reason or "requested"}
                _store_state(execution, state)
                execution.status = STATUS_RUNNING
                request.status = "cancelled"
                request.finished_at = now_utc()
            elif current.get("status") in {"cancelled", "failed", "succeeded", "skipped"}:
                request.status = "cancelled" if current.get("status") == "cancelled" else "cancel_failed"
                request.last_error = f"node already {current.get('status')}"
                request.finished_at = now_utc()
        _emit_outbox(
            session,
            execution,
            "workflow.node.cancel_requested",
            node_id=node_id,
            payload={"request_id": request.id, "reason": reason},
        )
        session.commit()
        session.refresh(request)
        return request


def advance_parallel(execution_id: str) -> dict[str, Any]:
    """Claim and execute all currently-ready safe nodes with durable running markers."""
    with _session() as session:
        execution = _load(session, execution_id)
        if execution.status in TERMINAL or execution.status in SUSPENDED:
            return _result(execution)
        spec = dsl.load(execution.payload.get("spec") or {})
        state = _node_state(execution)
        candidates = _parallel_candidates(
            spec,
            state,
            set((execution.payload or {}).get("approved_nodes") or []),
        )
        if not candidates:
            session.rollback()
            return advance(execution_id)
        if len(candidates) == 1 and candidates[0].kind in {"approval", "form", "delay", "subflow"}:
            session.rollback()
            return advance(execution_id)
        _cancel_join_any_siblings(spec, state, candidates)
        candidates = [node for node in candidates if state.get(node.id, {}).get("status") != "cancelled"]
        if not candidates:
            _store_state(execution, state)
            _bump_step(execution, state)
            session.commit()
            return _result(execution)
        owner = f"workflow:{execution_id}:{secrets.token_hex(12)}"
        claimed = [(node, _claim_node(execution, node.id, owner)) for node in candidates]
        candidates = [node for node, lease in claimed if lease is not None]
        if not candidates:
            session.rollback()
            return _result(execution)
        leases = {node.id: lease for node, lease in claimed if lease is not None}
        scopes = {node.id: _scope(execution, spec, state) for node in candidates}
        for node in candidates:
            scopes[node.id]["_workflow_claim"] = {
                "owner": owner,
                "fence": leases[node.id][1],
            }
        claimed_at = datetime.now(UTC).isoformat()
        for node in candidates:
            state[node.id] = {
                "status": "running",
                "port": "out",
                "claimed_at": claimed_at,
                "claim_owner": owner,
                "claim_expires_at": leases[node.id][0].isoformat(),
                "claim_fence": leases[node.id][1],
            }
        execution.status = STATUS_RUNNING
        execution.current_node = candidates[0].id
        _store_state(execution, state)
        session.commit()

    async def run_claimed() -> list[Any]:
        task_nodes = {
            asyncio.create_task(
                asyncio.to_thread(
                    _execute_parallel_node,
                    execution_id,
                    node.id,
                    scopes[node.id],
                )
            ): node
            for node in candidates
        }
        heartbeat_seconds = max(
            1.0,
            min(settings.workflow_node_heartbeat_seconds, settings.workflow_node_lease_seconds / 2),
        )
        pending = set(task_nodes)
        while pending:
            done, pending = await asyncio.wait(
                pending,
                timeout=heartbeat_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in done:
                node = task_nodes[task]
                if task.cancelled() or task.exception() is not None:
                    continue
                cancel_ids: list[str] = []
                for join in spec.nodes:
                    if join.get("join", "all") != "any":
                        continue
                    preds = spec.predecessors(join.id)
                    winner_edges = [edge for edge in preds if edge.source == node.id]
                    result = task.result()
                    if isinstance(result, _ParallelWait):
                        continue
                    if not any(edge.matches(result.port) for edge in winner_edges):
                        continue
                    for edge in preds:
                        sibling = spec.by_id[edge.source]
                        default_cancellable = sibling.kind in {"agent", "branch", "noop", "loop"}
                        if (
                            edge.source != node.id
                            and edge.source in {item.id for item in candidates}
                            and bool(sibling.get("cancellable", default_cancellable))
                        ):
                            cancel_ids.append(edge.source)
                _request_cancel_nodes(execution_id, sorted(set(cancel_ids)), owner)
            if not pending:
                break
            await asyncio.to_thread(_heartbeat_nodes, execution_id, [node.id for node in candidates], owner)
        return await asyncio.gather(
            *task_nodes,
            return_exceptions=True,
        )

    try:
        results = asyncio.run(run_claimed())
    except BaseException:
        _release_nodes(execution_id, [node.id for node in candidates], owner)
        raise
    with _session() as session:
        execution = _load(session, execution_id)
        spec = dsl.load(execution.payload.get("spec") or {})
        state = _node_state(execution)
        failure_policy = spec.failure_policy
        waits = dict((execution.payload or {}).get("waits") or {})
        for node, result in zip(candidates, results, strict=True):
            lease = leases[node.id]
            claim = session.scalar(
                select(WorkflowNodeClaim)
                .where(
                    WorkflowNodeClaim.execution_id == execution_id,
                    WorkflowNodeClaim.node_id == node.id,
                )
                .with_for_update()
            )
            if claim is None or claim.owner != owner or claim.fence != lease[1]:
                logger.warning(
                    "discarding stale workflow node result",
                    extra={"fields": {"execution_id": execution_id, "node_id": node.id}},
                )
                continue
            if state.get(node.id, {}).get("status") == "cancelled":
                continue
            if isinstance(result, _ParallelWait):
                wait = {
                    "node_id": node.id,
                    "kind": result.kind,
                    "token": secrets.token_urlsafe(12),
                    "requested_at": datetime.now(UTC).isoformat(),
                    **result.payload,
                }
                waits[node.id] = wait
                state[node.id] = {"status": f"waiting_{result.kind}", "port": "out"}
                _emit_outbox(
                    session,
                    execution,
                    "workflow.node.waiting",
                    node_id=node.id,
                    payload={"kind": result.kind},
                )
                continue
            if isinstance(result, Exception):
                code = result.code if isinstance(result, nodes.NodeFailure) else "node_error"
                if code == "node_cancelled":
                    state[node.id] = {
                        "status": "cancelled",
                        "port": "out",
                        "reason": "join_any_short_circuit",
                    }
                    _emit_outbox(session, execution, "workflow.node.cancelled", node_id=node.id)
                    _finish_cancellation_requests(session, execution_id, node.id, "cancelled")
                    continue
                status = "cancel_failed" if claim.cancel_requested else "failed"
                state[node.id] = {"status": status, "port": "out", "error": code}
                _emit_outbox(
                    session,
                    execution,
                    f"workflow.node.{status}",
                    node_id=node.id,
                    payload={"error_code": code},
                )
                if claim.cancel_requested:
                    _finish_cancellation_requests(
                        session,
                        execution_id,
                        node.id,
                        "cancel_failed",
                        error=code,
                    )
                if str(node.get("on_error") or failure_policy) == "fail_fast":
                    _store_state(execution, state)
                    _fail(execution, code, f"节点 {node.id}：{result}")
                    session.commit()
                    _release_nodes(execution_id, [item.id for item in candidates], owner)
                    return _result(execution)
                continue
            state[node.id] = {
                "status": "cancel_failed" if claim.cancel_requested else "succeeded",
                "port": result.port,
            }
            _emit_outbox(
                session,
                execution,
                "workflow.node.cancel_failed" if claim.cancel_requested else "workflow.node.succeeded",
                node_id=node.id,
            )
            if claim.cancel_requested:
                _finish_cancellation_requests(
                    session,
                    execution_id,
                    node.id,
                    "cancel_failed",
                    error="node completed before cancellation took effect",
                )
            execution.node_outputs = {**(execution.node_outputs or {}), node.id: result.output}
        execution.current_node = None
        if waits:
            execution.payload = {**(execution.payload or {}), "waits": waits}
            execution.status = STATUS_WAITING_INTERACTION
        _store_state(execution, state)
        _bump_step(execution, state)
        session.commit()
        _release_nodes(execution_id, [node.id for node in candidates], owner)
        return _result(execution)


def _run_with_retry(
    session: Session,
    execution: WorkflowExecution,
    spec: dsl.WorkflowSpec,
    node: dsl.Node,
    scope: dict[str, Any],
    cancellation_requested=None,
) -> nodes.NodeResult:
    policy = node.get("retry") or {}
    max_attempts = int(policy.get("max") or 1) if isinstance(policy, dict) else 1
    max_attempts = max(1, min(max_attempts, 10))
    backoff = str(policy.get("backoff") or "none") if isinstance(policy, dict) else "none"

    executor = nodes.NodeExecutor(
        session,
        execution,
        spec,
        cancellation_requested=cancellation_requested,
    )
    last: nodes.NodeFailure | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return asyncio.run(executor.run(node, scope))
        except nodes.ApprovalSuspend:
            raise
        except (nodes.FormSuspend, nodes.DelaySuspend, nodes.SubflowSuspend):
            raise
        except nodes.NodeFailure as failure:
            last = failure
            if failure.code in _NO_RETRY_CODES or attempt == max_attempts:
                raise
        except Exception as exc:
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
        terminals = [node.id for node in spec.nodes if not spec.outgoing(node.id) and node.id in outputs]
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


def _suspend_form(execution: WorkflowExecution, node: dsl.Node, suspend: nodes.FormSuspend) -> None:
    payload = dict(execution.payload or {})
    payload["form"] = {
        "node_id": node.id,
        "ask": suspend.ask,
        "fields": suspend.fields,
        "token": secrets.token_urlsafe(12),
        "requested_at": datetime.now(UTC).isoformat(),
    }
    execution.payload = payload
    execution.status = STATUS_WAITING_FORM
    execution.started_at = execution.started_at or now_utc()


def _suspend_delay(execution: WorkflowExecution, node: dsl.Node, suspend: nodes.DelaySuspend) -> None:
    payload = dict(execution.payload or {})
    payload["delay"] = {
        "node_id": node.id,
        "resume_at": suspend.resume_at.isoformat(),
        "token": secrets.token_urlsafe(12),
    }
    execution.payload = payload
    execution.status = STATUS_WAITING_DELAY
    execution.started_at = execution.started_at or now_utc()


def _suspend_subflow(execution: WorkflowExecution, node: dsl.Node, suspend: nodes.SubflowSuspend) -> None:
    payload = dict(execution.payload or {})
    payload["subflow"] = {
        "node_id": node.id,
        "workflow": suspend.workflow,
        "input": suspend.input,
        "child_execution_id": None,
        "token": secrets.token_urlsafe(12),
    }
    execution.payload = payload
    execution.status = STATUS_WAITING_SUBFLOW
    execution.started_at = execution.started_at or now_utc()


def _select_wait(
    payload: dict[str, Any], kind: str, token: str | None, legacy_key: str
) -> tuple[dict[str, Any], bool]:
    legacy = dict(payload.get(legacy_key) or {})
    if legacy:
        return legacy, True
    matches = [
        dict(wait)
        for wait in (payload.get("waits") or {}).values()
        if isinstance(wait, dict) and wait.get("kind") == kind and (token is None or wait.get("token") == token)
    ]
    if len(matches) != 1:
        raise AppError(
            ErrorCode.CONFLICT,
            f"expected exactly one pending {kind}; provide its token",
            status_code=409,
        )
    return matches[0], False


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
        if execution.status not in {STATUS_WAITING_APPROVAL, STATUS_WAITING_INTERACTION}:
            raise AppError(
                ErrorCode.CONFLICT,
                f"执行当前状态是 {execution.status}，没有待审批的节点",
                status_code=409,
            )
        payload = dict(execution.payload or {})
        approval, legacy = _select_wait(payload, "approval", token, "approval")
        if token and approval.get("token") != token:
            raise AppError(ErrorCode.CONFLICT, "审批令牌不匹配", status_code=409)

        node_id = approval.get("node_id")
        state = _node_state(execution)
        if not node_id:
            raise AppError(ErrorCode.INTERNAL_ERROR, "执行记录里没有待审批节点", status_code=500)

        rerun = bool(approval.get("rerun"))
        if legacy:
            payload.pop("approval", None)
        else:
            waits = dict(payload.get("waits") or {})
            waits.pop(str(node_id), None)
            payload["waits"] = waits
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
        execution.status = STATUS_WAITING_INTERACTION if payload.get("waits") else STATUS_RUNNING
        session.commit()
        if payload.get("waits"):
            return _result(execution)

    return run_to_completion(execution_id)


def _complete_node(execution: WorkflowExecution, node_id: str, output: dict[str, Any]) -> None:
    session = object_session(execution)
    if session is not None and session.get(WorkflowNodeResult, (execution.id, node_id)) is None:
        session.add(
            WorkflowNodeResult(
                execution_id=execution.id,
                node_id=node_id,
                idempotency_key=f"workflow-node:{execution.id}:{node_id}",
                tenant_id=execution.tenant_id,
                fence=0,
                status="succeeded",
                port="out",
                output=output,
            )
        )
    state = _node_state(execution)
    state[node_id] = {"status": "succeeded", "port": "out"}
    execution.node_outputs = {**(execution.node_outputs or {}), node_id: output}
    execution.current_node = None
    _store_state(execution, state)
    _bump_step(execution, state)
    execution.status = STATUS_RUNNING


def _coerce_form_value(field: dict[str, Any], value: Any) -> Any:
    kind = str(field.get("type") or "text")
    if kind == "number":
        if isinstance(value, bool):
            raise ValueError("期望数字")
        return float(value)
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in ("true", "false"):
            return value.lower() == "true"
        raise ValueError("期望布尔值")
    if kind == "select":
        options = [str(item) for item in field.get("options") or []]
        if str(value) not in options:
            raise ValueError(f"必须是 {options} 之一")
        return str(value)
    return str(value)


def submit_form(
    execution_id: str,
    values: dict[str, Any],
    *,
    actor: str,
    token: str | None = None,
) -> dict[str, Any]:
    """提交表单节点；校验字段后把节点标成功并续跑。"""
    with _session() as session:
        execution = _load(session, execution_id)
        if execution.status not in {STATUS_WAITING_FORM, STATUS_WAITING_INTERACTION}:
            raise AppError(
                ErrorCode.CONFLICT,
                f"执行当前状态是 {execution.status}，没有待提交的表单",
                status_code=409,
            )
        payload = dict(execution.payload or {})
        form, legacy = _select_wait(payload, "form", token, "form")
        if token and form.get("token") != token:
            raise AppError(ErrorCode.CONFLICT, "表单令牌不匹配", status_code=409)
        node_id = str(form.get("node_id") or "")
        fields = list(form.get("fields") or [])
        if not node_id:
            raise AppError(ErrorCode.INTERNAL_ERROR, "执行记录里没有待提交表单", status_code=500)

        known = {str(field.get("name")) for field in fields}
        unknown = set(values) - known
        if unknown:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"未知表单字段：{', '.join(sorted(unknown))}",
                status_code=422,
            )
        typed: dict[str, Any] = {}
        for field in fields:
            name = str(field.get("name"))
            raw = values.get(name)
            required = bool(field.get("required"))
            if raw in (None, ""):
                if required:
                    raise AppError(ErrorCode.VALIDATION_ERROR, f"字段 {name} 必填", status_code=422)
                continue
            try:
                typed[name] = _coerce_form_value(field, raw)
            except (TypeError, ValueError) as exc:
                raise AppError(ErrorCode.VALIDATION_ERROR, f"字段 {name} 无效：{exc}", status_code=422) from exc

        if legacy:
            payload.pop("form", None)
        else:
            waits = dict(payload.get("waits") or {})
            waits.pop(node_id, None)
            payload["waits"] = waits
        execution.payload = payload
        _complete_node(execution, node_id, {"values": typed, "submitted_by": actor})
        if payload.get("waits"):
            execution.status = STATUS_WAITING_INTERACTION
        session.commit()
        has_waits = bool(payload.get("waits"))
        waiting_result = _result(execution) if has_waits else None

    _notify_parent(execution_id)
    if has_waits:
        assert waiting_result is not None
        return waiting_result
    result = run_to_completion(execution_id)
    _notify_parent(execution_id)
    return result


def resume_due_delays(now: datetime | None = None) -> int:
    """把所有到期的 delay 节点续跑；返回处理数量。"""
    moment = now or datetime.now(UTC)
    with _session() as session:
        ids = list(
            session.scalars(
                select(WorkflowExecution.id)
                .where(WorkflowExecution.status.in_([STATUS_WAITING_DELAY, STATUS_WAITING_INTERACTION]))
                .execution_options(**{INCLUDE_ALL_TENANTS: True})
            ).all()
        )
    resumed = 0
    for execution_id in ids:
        with _session() as session:
            execution = _load(session, execution_id)
            payload = dict(execution.payload or {})
            waits = dict(payload.get("waits") or {})
            delays = [dict(payload.get("delay") or {})] if payload.get("delay") else []
            delays.extend(
                dict(wait) for wait in waits.values() if isinstance(wait, dict) and wait.get("kind") == "delay"
            )
            completed = 0
            for delay in delays:
                try:
                    resume_at = datetime.fromisoformat(str(delay.get("resume_at")))
                except ValueError:
                    continue
                if resume_at.tzinfo is None:
                    resume_at = resume_at.replace(tzinfo=UTC)
                node_id = str(delay.get("node_id") or "")
                if resume_at > moment or not node_id:
                    continue
                payload.pop("delay", None)
                waits.pop(node_id, None)
                execution.payload = {**payload, "waits": waits}
                _complete_node(
                    execution,
                    node_id,
                    {"resumed_at": moment.isoformat(), "requested_at": delay.get("resume_at")},
                )
                completed += 1
            if not completed:
                continue
            if waits:
                execution.status = STATUS_WAITING_INTERACTION
            session.commit()
        resumed += completed
        _notify_parent(execution_id)
        if not waits:
            run_to_completion(execution_id)
    return resumed


def resume_waiting_subflows() -> int:
    """后台循环：重试等待子流程的父执行（子执行可能已结束或仍在等人工）。"""
    with _session() as session:
        ids = list(
            session.scalars(
                select(WorkflowExecution.id)
                .where(WorkflowExecution.status.in_([STATUS_WAITING_SUBFLOW, STATUS_WAITING_INTERACTION]))
                .execution_options(**{INCLUDE_ALL_TENANTS: True})
            ).all()
        )
    for execution_id in ids:
        try:
            drive_subflow(execution_id)
        except Exception:
            logger.exception(
                "resume waiting subflow failed",
                extra={"fields": {"execution_id": execution_id}},
            )
    return len(ids)


def _publish_workflow_outbox_event(event: WorkflowOutboxEvent) -> None:
    logger.info(
        "workflow outbox event",
        extra={
            "fields": {
                "event_id": event.id,
                "event_type": event.event_type,
                "execution_id": event.execution_id,
                "node_id": event.node_id,
            }
        },
    )
    record_runtime_event(kind="workflow_outbox", status=event.event_type)


def drain_workflow_outbox(limit: int = 100) -> int:
    """Publish committed workflow events; retries leave events pending for the next sweep."""
    with _session() as session:
        events = list(
            session.scalars(
                select(WorkflowOutboxEvent)
                .where(
                    WorkflowOutboxEvent.status == "pending",
                    WorkflowOutboxEvent.available_at <= now_utc(),
                )
                .order_by(WorkflowOutboxEvent.created_at, WorkflowOutboxEvent.id)
                .limit(max(1, min(limit, 500)))
                .execution_options(**{INCLUDE_ALL_TENANTS: True})
            ).all()
        )
        for event in events:
            try:
                _publish_workflow_outbox_event(event)
                event.status = "published"
                event.published_at = now_utc()
                event.last_error = None
            except Exception as exc:
                event.attempts += 1
                event.last_error = str(exc)[:2000] or type(exc).__name__
                if event.attempts >= max(1, settings.workflow_outbox_max_attempts):
                    event.status = "dead_letter"
                    event.dead_lettered_at = now_utc()
                else:
                    delay = min(
                        max(1.0, settings.workflow_outbox_retry_max_seconds),
                        max(0.1, settings.workflow_outbox_retry_base_seconds)
                        * (2 ** max(0, event.attempts - 1)),
                    )
                    event.available_at = now_utc() + timedelta(seconds=delay)
                logger.exception("workflow outbox publish failed")
        session.commit()
        return sum(event.status == "published" for event in events)


def replay_outbox_event(event_id: str) -> WorkflowOutboxEvent:
    with _session() as session:
        event = session.get(WorkflowOutboxEvent, event_id)
        if event is None:
            raise AppError(ErrorCode.NOT_FOUND, "workflow outbox event not found", status_code=404)
        if event.status != "dead_letter":
            raise AppError(ErrorCode.CONFLICT, "only dead-letter events can be replayed", status_code=409)
        event.status = "pending"
        event.attempts = 0
        event.available_at = now_utc()
        event.dead_lettered_at = None
        event.last_error = None
        session.commit()
        session.refresh(event)
        return event


def recover_expired_workflow_leases(limit: int = 100) -> int:
    """Resume executions whose worker disappeared after its node lease expired."""
    with _session() as session:
        execution_ids = list(
            session.scalars(
                select(WorkflowNodeClaim.execution_id)
                .join(WorkflowExecution, WorkflowExecution.id == WorkflowNodeClaim.execution_id)
                .where(
                    WorkflowNodeClaim.owner != "",
                    WorkflowNodeClaim.lease_expires_at <= now_utc(),
                    WorkflowExecution.status == STATUS_RUNNING,
                )
                .distinct()
                .limit(max(1, min(limit, 500)))
                .execution_options(**{INCLUDE_ALL_TENANTS: True})
            ).all()
        )
    recovered = 0
    for execution_id in execution_ids:
        try:
            run_to_completion(str(execution_id))
            recovered += 1
        except Exception:
            logger.exception(
                "expired workflow lease recovery failed",
                extra={"fields": {"execution_id": execution_id}},
            )
    return recovered


def expire_cancellation_requests(limit: int = 100) -> int:
    """Fence timed-out workers and make an unconfirmed cancellation explicit."""
    with _session() as session:
        requests = list(
            session.scalars(
                select(WorkflowCancellationRequest)
                .where(
                    WorkflowCancellationRequest.status == "cancel_requested",
                    WorkflowCancellationRequest.deadline_at <= now_utc(),
                )
                .limit(max(1, min(limit, 500)))
                .with_for_update(skip_locked=True)
                .execution_options(**{INCLUDE_ALL_TENANTS: True})
            ).all()
        )
        for request in requests:
            request.status = "cancel_failed"
            request.last_error = "cancellation was not confirmed before its deadline"
            request.finished_at = now_utc()
            claim = session.get(WorkflowNodeClaim, (request.execution_id, request.node_id))
            if claim is not None:
                claim.owner = ""
                claim.fence += 1
                claim.cancel_requested = True
                claim.lease_expires_at = now_utc()
                claim.heartbeat_at = now_utc()
        session.commit()
        return len(requests)


async def maintenance_loop() -> None:
    """到期 delay + 等待子流程的周期回收。"""
    import asyncio

    from app.core.config import settings

    interval = max(1.0, settings.workflow_delay_sweep_tick_seconds)
    while True:
        try:
            await asyncio.sleep(interval)
            async with leader_lease("workflow_maintenance", ttl_seconds=max(30.0, interval * 3)) as leader:
                if leader:
                    resume_due_delays()
                    resume_waiting_subflows()
                    expire_cancellation_requests()
                    recover_expired_workflow_leases()
                    drain_workflow_outbox()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("workflow maintenance tick failed")


def _resolve_subflow(db: Session, reference: str) -> Workflow:
    workflow = db.get(Workflow, reference)
    if workflow is None:
        workflow = db.scalar(select(Workflow).where(Workflow.name == reference))
    if workflow is None:
        raise nodes.NodeFailure("subflow_not_found", f"子流程不存在：{reference}")
    if not workflow.enabled:
        raise nodes.NodeFailure("subflow_disabled", f"子流程已停用：{workflow.name}")
    return workflow


def drive_subflow(execution_id: str) -> dict[str, Any]:
    """推进一个 waiting_subflow 的父执行：创建/检查子执行并合并输出。"""
    from app.workflows import execution as execution_mod

    with _session() as session:
        parent = _load(session, execution_id)
        if parent.status not in {STATUS_WAITING_SUBFLOW, STATUS_WAITING_INTERACTION}:
            return _result(parent)
        payload = dict(parent.payload or {})
        legacy = bool(payload.get("subflow"))
        if legacy:
            info = dict(payload.get("subflow") or {})
        else:
            info = next(
                (
                    dict(wait)
                    for wait in (payload.get("waits") or {}).values()
                    if isinstance(wait, dict) and wait.get("kind") == "subflow"
                ),
                {},
            )
        if not info:
            return _result(parent)
        node_id = str(info.get("node_id") or "")
        reference = str(info.get("workflow") or "")
        child_id = info.get("child_execution_id")

        if not child_id:
            try:
                workflow = _resolve_subflow(session, reference)
            except nodes.NodeFailure as failure:
                _fail(parent, failure.code, failure.message)
                session.commit()
                return _result(parent)
            chain = list((parent.payload or {}).get("subflow_chain") or [])
            if not chain and parent.workflow_id:
                chain = [parent.workflow_id]
            depth = int((parent.payload or {}).get("subflow_depth") or 0) + 1
            if depth > settings.workflow_subflow_max_depth:
                _fail(
                    parent,
                    "subflow_too_deep",
                    f"子流程嵌套超过上限 {settings.workflow_subflow_max_depth}",
                )
                session.commit()
                return _result(parent)
            if workflow.id in chain:
                _fail(parent, "subflow_cycle", f"子流程出现环：{workflow.name}")
                session.commit()
                return _result(parent)

            child = start(session, workflow, payload_input=dict(info.get("input") or {}))
            child.payload = {
                **(child.payload or {}),
                "parent_execution_id": parent.id,
                "subflow_depth": depth,
                "subflow_chain": [*chain, workflow.id],
            }
            updated = {**info, "child_execution_id": child.id}
            parent_payload = dict(parent.payload or {})
            if legacy:
                parent_payload["subflow"] = updated
            else:
                waits = dict(parent_payload.get("waits") or {})
                waits[node_id] = updated
                parent_payload["waits"] = waits
            parent.payload = parent_payload
            session.commit()
            child_id = child.id

        child = session.get(WorkflowExecution, str(child_id))
        if child is None:
            _fail(parent, "subflow_child_missing", "子流程执行记录不存在")
            session.commit()
            return _result(parent)
        child_status = child.status

    # 子执行可能还在 pending/running：交给它自己的推进器。
    if child_status not in TERMINAL:
        execution_mod.run_to_completion(str(child_id))
        with _session() as session:
            child = _load(session, str(child_id))
            child_status = child.status

    with _session() as session:
        parent = _load(session, execution_id)
        if parent.status not in {STATUS_WAITING_SUBFLOW, STATUS_WAITING_INTERACTION}:
            return _result(parent)
        payload = dict(parent.payload or {})
        legacy = bool(payload.get("subflow"))
        if legacy:
            info = dict(payload.get("subflow") or {})
        else:
            info = next(
                (
                    dict(wait)
                    for wait in (payload.get("waits") or {}).values()
                    if isinstance(wait, dict) and wait.get("kind") == "subflow"
                ),
                {},
            )
        node_id = str(info.get("node_id") or "")
        child = session.get(WorkflowExecution, str(info.get("child_execution_id") or ""))
        if child is None:
            _fail(parent, "subflow_child_missing", "子流程执行记录不存在")
            session.commit()
            return _result(parent)
        if child.status == "failed":
            _fail(
                parent,
                "subflow_failed",
                f"子流程 {child.id} 失败：{child.error_code or ''} {child.error_message or ''}".strip(),
            )
            session.commit()
            return _result(parent)
        if child.status != STATUS_SUCCEEDED:
            # 子流程还在等表单/审批/延时，父执行继续等待。
            return _result(parent)
        payload = dict(parent.payload or {})
        if legacy:
            payload.pop("subflow", None)
        else:
            waits = dict(payload.get("waits") or {})
            waits.pop(node_id, None)
            payload["waits"] = waits
        parent.payload = payload
        _complete_node(parent, node_id, {"execution_id": child.id, "output": child.output})
        if payload.get("waits"):
            parent.status = STATUS_WAITING_INTERACTION
        session.commit()
        has_waits = bool(payload.get("waits"))

    _notify_parent(execution_id)
    if has_waits:
        return drive_subflow(execution_id)
    result = run_to_completion(execution_id)
    _notify_parent(execution_id)
    return result


def _notify_parent(execution_id: str) -> None:
    """子执行结束后唤醒等待它的父执行；失败只记日志，不改变子执行结果。"""
    try:
        with _session() as session:
            execution = _load(session, execution_id)
            parent_id = (execution.payload or {}).get("parent_execution_id")
            if not parent_id or execution.status not in TERMINAL:
                return
        drive_subflow(str(parent_id))
    except Exception:
        logger.exception("notify parent workflow failed", extra={"fields": {"execution_id": execution_id}})


def run_to_completion(execution_id: str, *, max_steps: int = 200) -> dict[str, Any]:
    result: dict[str, Any] = {"status": STATUS_PENDING, "step": 0, "node": None}
    for _ in range(max_steps):
        result = advance_parallel(execution_id)
        if result["status"] in TERMINAL:
            break
        if result["status"] in {STATUS_WAITING_SUBFLOW, STATUS_WAITING_INTERACTION}:
            result = drive_subflow(execution_id)
            if result["status"] in SUSPENDED:
                break
            if result["status"] in TERMINAL:
                break
            continue
        if result["status"] in SUSPENDED:
            break
    return result


def resume(execution_id: str) -> dict[str, Any]:
    with _session() as session:
        execution = _load(session, execution_id)
        if execution.status in TERMINAL or execution.status in SUSPENDED:
            return _result(execution)
    return run_to_completion(execution_id)


def replay_failed_node(execution_id: str, node_id: str) -> dict[str, Any]:
    """Manually clear one dead-lettered node and resume from its durable predecessors."""
    with _session() as session:
        execution = _load(session, execution_id)
        state = _node_state(execution)
        node_state = state.get(node_id) or {}
        if node_state.get("status") not in {"failed", "cancel_failed", "cancelled"}:
            raise AppError(
                ErrorCode.CONFLICT,
                f"node {node_id} is not replayable ({node_state.get('status') or 'missing'})",
                status_code=409,
            )
        spec = dsl.load(execution.payload.get("spec") or {})
        if node_id not in spec.by_id:
            raise AppError(ErrorCode.NOT_FOUND, f"node {node_id} not found", status_code=404)
        if spec.by_id[node_id].kind == "agent":
            from app.models.entities import Run

            prior = session.get(Run, nodes.agent_attempt_id(execution, node_id))
            if prior and prior.status not in {"failed", "cancelled", "succeeded"}:
                raise AppError(ErrorCode.CONFLICT, "原运行仍在执行或等待审批", status_code=409)
            claimed = session.execute(
                update(WorkflowExecution)
                .where(
                    WorkflowExecution.id == execution_id,
                    WorkflowExecution.status == "failed",
                    WorkflowExecution.attempts == execution.attempts,
                )
                .values(status=STATUS_RUNNING)
            )
            if claimed.rowcount != 1:
                raise AppError(ErrorCode.CONFLICT, "请等待工作流结束后重试失败节点", status_code=409)
            if prior and prior.status in {"failed", "cancelled"}:
                retries = dict(execution.payload.get("manual_agent_retries", {}))
                retries[node_id] = retries.get(node_id, 0) + 1
                execution.payload = {**execution.payload, "manual_agent_retries": retries}
            if spec.by_id[node_id].get("stage_review") is True:
                epochs = dict(execution.payload.get("review_epochs", {}))
                epochs[node_id] = epochs.get(node_id, 0) + 1
                execution.payload = {**execution.payload, "review_epochs": epochs}
        state.pop(node_id, None)
        outputs = dict(execution.node_outputs or {})
        outputs.pop(node_id, None)
        persisted = session.get(WorkflowNodeResult, (execution_id, node_id))
        if persisted is not None:
            session.delete(persisted)
        execution.node_outputs = outputs
        execution.error_code = None
        execution.error_message = None
        execution.finished_at = None
        execution.current_node = None
        execution.status = STATUS_RUNNING
        _store_state(execution, state)
        _bump_step(execution, state)
        session.commit()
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


def _scope(execution: WorkflowExecution, spec: dsl.WorkflowSpec, state: dict[str, Any]) -> dict[str, Any]:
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
