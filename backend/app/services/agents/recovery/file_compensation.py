"""Checked file compensation shared by the operator and opt-in failure handling."""

import os
import socket
from difflib import unified_diff

from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_AGENTS
from app.models.entities import Agent, Run, ToolInvocation
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.tooling.workspace.local_directory import (
    LOCAL_DIRECTORY_WRITE_TOOLS,
    create_local_file,
    modify_local_file,
    read_local_file,
    remove_checkpoint_file,
)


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


def restore_files(agent, invocations, finished):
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
    return checkpoints


def _finish_job(run, state):
    job = (run.chat_controls or {}).get("_file_compensation")
    if job:
        run.chat_controls = {**run.chat_controls, "_file_compensation": {**job, "state": state}}


def compensate_failure(db, run_id, principal, *, attempt=0):
    if not principal or not principal.can(WRITE_AGENTS):
        return
    run = db.scalar(
        select(Run).where(Run.id == run_id).with_for_update().execution_options(populate_existing=True)
    )
    if (
        not run
        or run.status != "failed"
        or not run.finished_at
        or run.checkpoint is not None
        or run.parent_run_id
        or not principal.key_id
        or principal.key_id != run.key_id
        or (run.chat_controls or {}).get("rollback_files_on_failure") is not True
    ):
        return
    job = run.chat_controls.get("_file_compensation")
    if job and (
        job["attempt"] != attempt
        or job["host"] != socket.gethostname()
        or job["state"] not in {"pending", "exhausted"}
    ):
        return
    agent = db.get(Agent, run.agent_id, populate_existing=True)
    if not agent:
        return
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    invocations = list(
        db.scalars(
            select(ToolInvocation)
            .where(ToolInvocation.run_id == run.id, ToolInvocation.tool_name.in_(LOCAL_DIRECTORY_WRITE_TOOLS))
            .order_by(ToolInvocation.started_at, ToolInvocation.id)
            .with_for_update()
        )
    )
    if not invocations or all((i.file_checkpoint or {}).get("rewound") for i in invocations):
        _finish_job(run, "skipped")
        db.commit()
        return
    try:
        checkpoints = restore_files(agent, invocations, True)
    except AppError as error:
        if not isinstance(error.__cause__, OSError):
            _finish_job(run, "blocked")
        decision = "deny"
        detail = {"error": str(error.code)}
    else:
        decision = "allow"
        detail = {"files": len(checkpoints)}
        _finish_job(run, "completed")
    AuditService(db).record(
        action="run.file_checkpoint.compensate",
        actor=f"key:{principal.key_id}",
        resource=f"run:{run.id}",
        decision=decision,
        reason="失败任务文件补偿",
        detail=detail,
    )
    db.commit()
