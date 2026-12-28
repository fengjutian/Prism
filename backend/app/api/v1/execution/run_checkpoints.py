"""运行的文件检查点：预览与回滚。

运行期间对本地目录做的写操作会留下检查点。这里提供两个端点：看「这次运行改了哪些
文件、改成什么样」，以及把文件回滚到写入前的内容。回滚按写入顺序反向撤销，失败时
尽力回滚已撤销的部分，并留下审计记录。
"""

from __future__ import annotations

import os
from copy import deepcopy
from difflib import unified_diff
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.v1.execution.run import _read_run
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.result import affected_rows
from app.db.session import get_db
from app.models.entities import (
    Agent,
    Conversation,
    MediaJob,
    Message,
    RunEvent,
    ToolArtifact,
    ToolInvocation,
    ToolReceipt,
)
from app.services.agents import goal_plans
from app.services.agents.chat_limits import private_turn
from app.services.agents.task_recovery import MARK
from app.services.audit.service import AuditService
from app.services.conversations.conversation_fork import fork_conversation
from app.services.governance import abac
from app.services.media import video_provider
from app.services.tooling.core.receipts import verify_local_receipt
from app.services.tooling.workspace.local_directory import (
    LOCAL_DIRECTORY_WRITE_TOOLS,
    create_local_file,
    modify_local_file,
    read_local_file,
    remove_checkpoint_file,
)

router = APIRouter(prefix="/api/v1", tags=["runs"], dependencies=[Depends(get_principal)])


def _run_file_checkpoints(db: Session, principal: Principal, run_id: str):
    run = _read_run(db, principal, run_id)
    agent = get_or_404(db, Agent, run.agent_id or "", "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    invocations = list(
        db.scalars(
            select(ToolInvocation)
            .where(
                ToolInvocation.run_id == run_id,
                ToolInvocation.tool_name.in_(LOCAL_DIRECTORY_WRITE_TOOLS),
            )
            .order_by(ToolInvocation.started_at, ToolInvocation.id)
        )
    )
    return agent, invocations, run.finished_at is not None and run.checkpoint is None


def _checkpoint_plan(agent, invocations, finished):
    reason = None if finished else "Run is still active or waiting for approval"
    groups = {}
    for invocation in invocations:
        checkpoint = invocation.file_checkpoint
        if not checkpoint:
            if invocation.status in {"succeeded", "running"}:
                reason = "A file write has no checkpoint"
            continue
        path = checkpoint["path"]
        key = os.path.normcase(path)
        previous = groups.get(key)
        if previous is not None and (
            previous["after"] != checkpoint["before"] or previous["grant_key"] != checkpoint["grant_key"]
        ):
            reason = "File contents changed between writes"
        groups[key] = {**checkpoint, "before": previous["before"] if previous else checkpoint["before"]}
    files = []
    for checkpoint in groups.values():
        path = checkpoint["path"]
        conflict = None
        if checkpoint.get("rewound"):
            reason = "Already rewound"
        elif agent.local_directory_access != "edit" or agent.local_directory_grant_key != checkpoint["grant_key"]:
            raise AppError(ErrorCode.POLICY_DENIED, "Directory authorization has changed", status_code=403)
        else:
            try:
                current = read_local_file({"path": path}, grant_key=checkpoint["grant_key"])["text"]
                if current != checkpoint["after"]:
                    conflict = "File contents changed after the run"
            except AppError:
                conflict = "File is missing, unreadable, or outside the current grant"
            if conflict:
                reason = "Resolve file conflicts before rewinding"
        files.append(
            {
                "path": path,
                "conflict": conflict is not None,
                "reason": conflict,
                "rewound": bool(checkpoint.get("rewound")),
                "diff": "".join(
                    line if line.endswith("\n") else line + "\n"
                    for line in unified_diff(
                        (checkpoint["before"] or "").splitlines(keepends=True),
                        checkpoint["after"].splitlines(keepends=True),
                        fromfile="/dev/null" if checkpoint["before"] is None else f"a/{path}",
                        tofile=f"b/{path}",
                    )
                ),
            }
        )
    return list(groups.values()), {"files": files, "reason": reason, "can_rewind": bool(files) and reason is None}


@router.get("/runs/{run_id}/file-checkpoints")
def preview_file_checkpoints(
    run_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent, invocations, finished = _run_file_checkpoints(db, principal, run_id)
    _, preview = _checkpoint_plan(agent, invocations, finished)
    return preview


@router.post("/runs/{run_id}/file-checkpoints/rewind")
def rewind_file_checkpoint(
    run_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent, invocations, finished = _run_file_checkpoints(db, principal, run_id)
    checkpoints, preview = _checkpoint_plan(agent, invocations, finished)
    if not preview["can_rewind"]:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            preview["reason"] or "No file checkpoints",
            status_code=409,
        )
    applied = []
    try:
        for checkpoint in checkpoints:
            path, before, after = checkpoint["path"], checkpoint["before"], checkpoint["after"]
            grant = checkpoint["grant_key"]
            if before is None:
                remove_checkpoint_file(path, grant_key=grant, expected_text=after)
            else:
                modify_local_file({"path": path, "text": before}, grant_key=grant, expected_text=after)
            applied.append(checkpoint)
    except (AppError, OSError, ValueError) as exc:
        failed = []
        for checkpoint in reversed(applied):
            path, before = checkpoint["path"], checkpoint["before"]
            arguments = {"path": path, "text": checkpoint["after"]}
            try:
                if before is None:
                    create_local_file(arguments, grant_key=checkpoint["grant_key"])
                else:
                    modify_local_file(arguments, grant_key=checkpoint["grant_key"], expected_text=before)
            except AppError:
                failed.append(path)
        message = ("Could not restore: " + ", ".join(failed)) if failed else "File rewind failed"
        raise AppError(ErrorCode.VALIDATION_ERROR, message, status_code=409) from exc
    for invocation in invocations:
        if invocation.file_checkpoint:
            invocation.file_checkpoint = {**invocation.file_checkpoint, "rewound": True}
    AuditService(db).record(
        action="run.file_checkpoint.rewind",
        actor=f"key:{principal.key_id}",
        resource=f"run:{run_id}",
        decision="allow",
        reason="Restored pre-write file content",
        detail={"paths": [checkpoint["path"] for checkpoint in checkpoints]},
    )
    db.commit()
    return {"paths": [checkpoint["path"] for checkpoint in checkpoints]}


class EffectDecision(BaseModel):
    verdict: Literal["applied", "not_applied"]
    evidence: str = Field(min_length=1, max_length=160, pattern=r"\S")


def _effect_rows(db: Session, principal: Principal, run_id: str):
    if principal.is_anonymous or principal.impersonator:
        raise AppError(ErrorCode.POLICY_DENIED, "请使用本人账号核验工具结果。", status_code=403)
    run = _read_run(db, principal, run_id)
    agent = get_or_404(db, Agent, run.agent_id or "", "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    if not run.finished_at or run.checkpoint or run.status in {"running", "waiting_approval"}:
        raise AppError(ErrorCode.CONFLICT, "请在运行结束后核验工具结果。", status_code=409)
    return (
        select(ToolReceipt, ToolInvocation)
        .join(ToolInvocation, ToolInvocation.id == ToolReceipt.invocation_id)
        .where(
            ToolReceipt.run_id == run_id,
            ToolInvocation.run_id == run_id,
            ToolInvocation.agent_id == agent.id,
            ToolInvocation.status.in_(["running", "failed"]),
        )
    )


@router.get("/runs/{run_id}/effects")
def inspect_effects(
    run_id: str, principal: Principal = Depends(require_permission(WRITE_AGENTS)), db: Session = Depends(get_db)
):
    return [
        {"id": call.id, "tool": call.tool_name, "review": receipt.review, "status": call.status}
        for receipt, call in db.execute(_effect_rows(db, principal, run_id))
    ]


@router.post("/runs/{run_id}/effects/{invocation_id}/probe")
def probe_effect(
    run_id: str,
    invocation_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    row = db.execute(_effect_rows(db, principal, run_id).where(ToolInvocation.id == invocation_id)).one_or_none()
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, "未找到待核验的工具调用。", status_code=404)
    _, call = row
    evidence = "unknown"
    if call.tool_name == "media.generate_video":
        job = db.scalar(
            select(MediaJob).where(
                MediaJob.run_id == run_id,
                MediaJob.invocation_id == call.id,
                MediaJob.agent_id == call.agent_id,
                MediaJob.kind == "video",
            )
        )
        if job and job.status in {"succeeded", "failed"}:
            evidence = job.status
        elif job and job.provider_job_id and job.provider == "http" and video_provider.configured():
            provider_id = job.provider_job_id
            db.rollback()
            try:
                evidence = video_provider.poll_video(provider_id)["status"]
            except AppError:
                evidence = "unknown"
        elif job:
            evidence = "queued" if job.status == "queued" else "unknown"
    elif call.file_checkpoint:
        try:
            verify_local_receipt(db, call)
            evidence = "file_matches"
        except AppError:
            evidence = "unknown"
    elif db.scalar(
        select(ToolArtifact.id).where(
            ToolArtifact.invocation_id == invocation_id,
            ToolArtifact.run_id == run_id,
            ToolArtifact.agent_id == call.agent_id,
        )
    ):
        evidence = "artifact"
    return {"evidence": evidence}


@router.post("/runs/{run_id}/effects/{invocation_id}/review")
def review_effect(
    run_id: str,
    invocation_id: str,
    body: EffectDecision,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    row = db.execute(_effect_rows(db, principal, run_id).where(ToolInvocation.id == invocation_id)).one_or_none()
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, "未找到待核验的工具调用。", status_code=404)
    receipt, call = row
    changed = db.execute(
        update(ToolReceipt)
        .where(
            ToolReceipt.id == receipt.id, ToolReceipt.invocation_id == invocation_id, ToolReceipt.review.is_(None)
        )
        .values(review=body.verdict)
    )
    if affected_rows(changed) != 1:
        db.rollback()
        raise AppError(ErrorCode.CONFLICT, "此调用已有核验结论。", status_code=409)
    AuditService(db).record(
        action="tool.effect.review",
        actor=f"key:{principal.key_id}",
        resource=f"invocation:{invocation_id}",
        run_id=run_id,
        decision="allow",
        reason="人工核验工具执行结果",
        detail={"tool": call.tool_name, "verdict": body.verdict, "evidence": body.evidence.strip()},
    )
    db.commit()
    return {"review": body.verdict}


@router.get("/runs/{run_id}/replay")
def replay_run(
    run_id: str,
    after: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """Return event metadata only, without re-executing tools or returning raw payloads."""
    run = _read_run(db, principal, run_id)
    events = list(
        db.scalars(
            select(RunEvent)
            .where(RunEvent.run_id == run.id, RunEvent.seq > after)
            .order_by(RunEvent.seq, RunEvent.id)
            .limit(limit + 1)
        )
    )
    frames = []
    for event in events[:limit]:
        fields = {
            key: value
            for key, value in (event.payload or {}).items()
            if key
            in {
                "status",
                "iteration",
                "verdict",
                "attempt",
                "stage",
                "tool",
                "artifact_id",
                "phase",
                "revision",
                "remaining",
            }
            and isinstance(value, (str, int, bool))
        }
        frames.append({"seq": event.seq, "type": event.type, "at": event.created_at, "fields": fields})
    marker = (run.checkpoint or [{}])[0].get(MARK) or {}
    return {
        "run_id": run.id,
        "status": run.status,
        "checkpoint_revision": marker.get("revision") if not private_turn(run) and not run.parent_run_id else None,
        "frames": frames,
        "next_after": frames[-1]["seq"] if len(events) > limit else None,
    }


@router.post("/runs/{run_id}/checkpoint/branch", status_code=201)
def branch_checkpoint(
    run_id: str,
    revision: str = Query(min_length=1, max_length=64),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """Fork through the original request, carrying only a detached goal plan."""
    run = _read_run(db, principal, run_id)
    first = (run.checkpoint or [{}])[0]
    marker = first.get(MARK) or {}
    message = db.get(Message, first.get("_checkpoint_user_message_id") or "")
    if (
        not message
        or message.role != "user"
        or message.conversation_id != run.conversation_id
        or not marker.get("revision")
        or marker["revision"] != revision
        or private_turn(run)
        or run.parent_run_id
    ):
        raise AppError(ErrorCode.CONFLICT, "断点不可分支或版本已变更", status_code=409)
    source = get_or_404(db, Conversation, run.conversation_id, "Conversation")
    abac.enforce(db, principal, action="write", resource_type="conversation", resource=source)
    fork, count = fork_conversation(db, source, up_to_message_id=message.id)
    fork.team_id = source.team_id
    plan = deepcopy((marker.get("goal_boundary") or {}).get("plan") or {})
    plan_id = None
    if plan.get("stages"):
        plan.pop("plan_id", None)
        plan.pop("started_at", None)
        row = goal_plans.record(db, None, plan)
        row.conversation_id = row.origin_conversation_id = fork.id
        row.agent_id = fork.agent_id
        plan_id = row.plan_id
    AuditService(db).record(
        action="run.checkpoint_branch",
        actor=principal_actor(principal),
        resource=f"conversation:{fork.id}",
        decision="allow",
        reason="分叉会话",
        detail={"source": source.id, "run_id": run.id, "messages": count},
    )
    db.commit()
    return {"conversation_id": fork.id, "plan_id": plan_id, "source_run_id": run.id, "messages": count}
