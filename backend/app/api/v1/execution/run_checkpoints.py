"""运行的文件检查点：预览与回滚。

运行期间对本地目录做的写操作会留下检查点。这里提供两个端点：看「这次运行改了哪些
文件、改成什么样」，以及把文件回滚到写入前的内容。回滚按写入顺序反向撤销，失败时
尽力回滚已撤销的部分，并留下审计记录。
"""

from __future__ import annotations

import os
from difflib import unified_diff

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, require_permission
from app.api.helpers import get_or_404
from app.api.v1.execution.run import _read_run
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent, ToolInvocation
from app.services.audit.service import AuditService
from app.services.governance import abac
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
