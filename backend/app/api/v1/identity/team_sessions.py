"""团队会话：会话创建、偏好、派发、看板、事件流、文件与交付验收。"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import SessionLocal, get_db
from app.models.entities import (
    Agent,
    AuditLog,
    Conversation,
    Message,
    Run,
    Team,
    TeamJob,
    TeamProject,
    ToolInvocation,
)
from app.schemas.dto import TeamRun
from app.services.agents.collaboration.team_jobs import enqueue, run_job
from app.services.agents.collaboration.team_runtime import jobs, team_profile
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.identity import teams
from app.services.tooling.isolated_plugin import offline_executor_available
from app.services.tooling.workspace.managed import ManagedWorkspace, desktop_binding, workspace_driver

router = APIRouter(prefix="/api/v1", tags=["teams"], dependencies=[Depends(get_principal)])


@router.post("/teams/{team_id}/sessions")
def create_team_session(
    team_id: str,
    desktop: bool = False,
    docker: bool = False,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> dict:
    team = get_or_404(db, Team, team_id, "团队")
    agent = get_or_404(db, Agent, team.supervisor_agent_id, "协调者")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    session = Conversation(agent_id=agent.id, title=f"团队：{team.name}", team_id=team.id)
    if docker and (desktop or not offline_executor_available()):
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "请选择单一工作区并启用离线 Docker 或 gVisor 执行器", status_code=422
        )
    if desktop:
        for _, member in teams.member_agents(db, team.id):
            abac.enforce(db, principal, action="read", resource_type="agent", resource=member)
        session.workspace_grants = desktop_binding(db, team)
    db.add(session)
    if docker:
        db.flush()
        owner = team_profile(db, team_id, principal.key_id).id
        db.add(TeamProject(session_id=session.id, owner=owner))
    db.commit()
    return {"id": session.id}


@router.get("/teams/{team_id}/sessions")
def list_team_sessions(
    team_id: str, principal: Principal = Depends(require_permission(WRITE_AGENTS)), db: Session = Depends(get_db)
) -> list[dict]:
    team = get_or_404(db, Team, team_id, "团队")
    agent = get_or_404(db, Agent, team.supervisor_agent_id, "协调者")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    sessions = db.scalars(
        select(Conversation)
        .where(
            Conversation.team_id == team.id,
            Conversation.agent_id == agent.id,
            Conversation.id.in_(select(Run.conversation_id).where(Run.key_id == principal.key_id)),
        )
        .order_by(Conversation.updated_at.desc())
        .limit(20)
    )
    return [{"id": s.id, "title": s.title, "updated": s.updated_at} for s in sessions]


def _board_run(db: Session, principal: Principal, team_id: str, session_id: str) -> Run | None:
    team = get_or_404(db, Team, team_id, "团队")
    session = get_or_404(db, Conversation, session_id, "协作会话")
    if session.team_id != team.id or session.agent_id != team.supervisor_agent_id:
        raise AppError(ErrorCode.NOT_FOUND, "协作会话不存在", status_code=404)
    project = db.get(TeamProject, session_id)
    if project and project.owner != team_profile(db, team_id, principal.key_id).id:
        raise AppError(ErrorCode.POLICY_DENIED, "不能访问其他凭据的项目", status_code=403)
    agent = get_or_404(db, Agent, session.agent_id, "协调者")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    run = db.scalar(
        select(Run)
        .where(Run.conversation_id == session.id, Run.agent_id == agent.id, Run.parent_run_id.is_(None))
        .order_by(Run.started_at.desc())
        .limit(1)
    )
    if run and run.key_id != principal.key_id:
        raise AppError(ErrorCode.POLICY_DENIED, "只能查看自己的协作任务", status_code=403)
    return run


class TeamPreferences(BaseModel):
    workspace: Literal["managed", "desktop", "docker"] = "managed"
    memory: str = Field(default="", max_length=4000)


@router.get("/teams/{team_id}/preferences")
def team_settings(
    team_id: str, principal: Principal = Depends(require_permission(WRITE_AGENTS)), db: Session = Depends(get_db)
):
    team = get_or_404(db, Team, team_id, "团队")
    agent = get_or_404(db, Agent, team.supervisor_agent_id, "协调者")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    profile = team_profile(db, team_id, principal.key_id)
    return {"memory": profile.memory, "workspace": profile.workspace, "offline": offline_executor_available()}


@router.put("/teams/{team_id}/preferences")
def save_team_settings(
    team_id: str,
    payload: TeamPreferences,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    team_settings(team_id, principal, db)
    profile = team_profile(db, team_id, principal.key_id)
    profile.memory = payload.memory.strip()
    profile.workspace = payload.workspace
    db.add(profile)
    db.commit()
    return team_settings(team_id, principal, db)


@router.post("/teams/{team_id}/sessions/{session_id}/dispatch", status_code=202)
async def dispatch_team(
    team_id: str,
    session_id: str,
    payload: TeamRun,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    previous = _board_run(db, principal, team_id, session_id)
    if session_id in jobs or (previous and previous.status in {"running", "waiting_approval"}):
        raise AppError(ErrorCode.CONFLICT, "当前协作仍在执行或等待审批", status_code=409)
    rid = enqueue(db, session_id, team_id, principal, payload.message)
    ready = asyncio.get_running_loop().create_future()
    jobs[session_id] = asyncio.create_task(
        run_job(principal.tenant_id, session_id, rid, os.getpid(), principal, ready)
    )
    return {"run_id": await asyncio.shield(ready)}


@router.get("/teams/{team_id}/sessions/{session_id}", dependencies=[Depends(require_permission(READ))])
def team_board(
    team_id: str,
    session_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> dict:
    root = _board_run(db, principal, team_id, session_id)
    job = db.get(TeamJob, session_id)
    if job and job.key_id == principal.key_id:
        if not root or (job.run_id != root.id and job.status in {"queued", "running", "interrupted"}):
            return {"id": job.run_id, "status": job.status, "members": [], "files": []}
        if root.id == job.run_id and root.status == "running" and job.status in {"uncertain", "failed"}:
            return {
                "id": job.run_id,
                "status": "failed",
                "error": "中断后无法安全续跑，请先核实已执行的操作。",
                "members": [],
                "files": [],
            }
    if not root:
        return {"status": "pending", "members": [], "files": []}
    children = db.scalars(select(Run).where(Run.parent_run_id == root.id).order_by(Run.started_at)).all()
    members = {agent.id: (member.role, agent) for member, agent in teams.member_agents(db, team_id)}
    visible = {
        agent.id
        for agent in abac.visible(
            db, principal, action="read", resource_type="agent", items=[agent for _, agent in members.values()]
        )
    }
    rows = []
    ids = [root.id]
    for child in children:
        if child.agent_id is None or child.agent_id not in visible or child.key_id != root.key_id:
            continue
        role, agent = members[child.agent_id]
        session = db.get(Conversation, child.conversation_id) if child.conversation_id else None
        if not session or session.agent_id != agent.id:
            continue
        ids.append(child.id)
        rows.append(
            {
                "id": child.id,
                "name": agent.name,
                "role": role,
                "task": session.title,
                "status": child.status,
                "error": child.error_code,
                "answer": _delivery(db, child),
            }
        )
    files = db.scalars(
        select(ToolInvocation.arguments).where(
            ToolInvocation.run_id.in_(ids),
            ToolInvocation.tool_name.in_(
                ["workspace.managed_write", "workspace.managed_edit", "workspace.managed_deliver"]
            ),
            ToolInvocation.status == "succeeded",
        )
    ).all()
    outputs = db.scalars(
        select(ToolInvocation.result).where(
            ToolInvocation.run_id.in_(ids),
            ToolInvocation.tool_name == "workspace.managed_run",
            ToolInvocation.status == "succeeded",
        )
    )
    paths = {f["path"] for f in files if f.get("path")}
    paths.update(r["output"] for r in outputs if isinstance(r, dict) and isinstance(r.get("output"), str))
    review = db.scalar(
        select(AuditLog)
        .where(AuditLog.action == "team.review", AuditLog.run_id == root.id)
        .order_by(AuditLog.seq.desc())
        .limit(1)
    )
    return {
        "id": root.id,
        "desktop": get_or_404(db, Conversation, session_id, "协作会话").workspace_grants is not None,
        "docker": db.get(TeamProject, session_id) is not None,
        "prompt": db.scalar(
            select(Message.content)
            .where(
                Message.conversation_id == session_id,
                Message.role == "user",
                Message.created_at >= root.started_at,
            )
            .order_by(Message.created_at)
            .limit(1)
        ),
        "status": root.status,
        "members": rows,
        "answer": _delivery(db, root),
        "files": sorted(paths),
        "review": review.detail if review else None,
        "error": root.error_code,
    }


@router.get("/teams/{team_id}/sessions/{session_id}/events", dependencies=[Depends(require_permission(READ))])
async def team_stream(
    team_id: str,
    session_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    _board_run(db, principal, team_id, session_id)
    db.commit()

    async def events():
        previous = ""
        for tick in range(240):
            with SessionLocal() as session:
                board = team_board(team_id, session_id, principal, session)
            data = json.dumps(board, ensure_ascii=False, default=str)
            if previous != data:
                yield f"event: board\ndata: {data}\n\n"
                previous = data
            elif tick % 20 == 0:
                yield ": keepalive\n\n"
            if board["status"] not in {"running", "queued", "pending", "interrupted"}:
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    )


def _delivery(db: Session, run: Run) -> str:
    if run.status in {"running", "failed", "cancelled"}:
        draft = db.get(Message, run.id)
        if draft and draft.role == "assistant" and draft.conversation_id == run.conversation_id:
            return (
                draft.content.removesuffix("\n\n> 回复未完成，以上为已生成的内容。")
                if run.status == "running"
                else draft.content
            )
    if run.status != "succeeded" or not run.finished_at:
        return ""
    return (
        db.scalar(
            select(Message.content)
            .where(
                Message.conversation_id == run.conversation_id,
                Message.role == "assistant",
                Message.created_at >= run.started_at,
                Message.created_at <= run.finished_at,
            )
            .order_by(Message.created_at.desc())
            .limit(1)
        )
        or ""
    )


class DeliveryReview(BaseModel):
    run_id: str = Field(min_length=1, max_length=40)
    accept: bool
    note: str = Field(default="", max_length=2000)


@router.get("/teams/{team_id}/sessions/{session_id}/files", dependencies=[Depends(require_permission(READ))])
def team_files(
    team_id: str,
    session_id: str,
    path: str | None = None,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> dict:
    run = _board_run(db, principal, team_id, session_id)
    if not run:
        raise AppError(ErrorCode.NOT_FOUND, "协作尚未开始", status_code=404)
    scope = workspace_driver(db, run.id, run.agent_id)
    workspace = ManagedWorkspace(scope) if isinstance(scope, str) else scope
    if path is not None:
        body = workspace.read(path)
        try:
            truncated = len(body) > 262144
            content = body.decode()
            if truncated:
                content = body[:262144].decode(errors="ignore")
            return {"path": path, "text": content, "truncated": truncated}
        except UnicodeError:
            return {"path": path, "binary": True, "size": len(body)}
    paths = workspace.paths()
    return {"backend": workspace.backend, "files": paths[:500], "truncated": len(paths) > 500}


@router.post("/teams/{team_id}/sessions/{session_id}/review", dependencies=[Depends(require_permission(READ))])
def review_delivery(
    team_id: str,
    session_id: str,
    payload: DeliveryReview,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> dict:
    run = _board_run(db, principal, team_id, session_id)
    if not run or run.id != payload.run_id or run.status != "succeeded" or not _delivery(db, run).strip():
        raise AppError(ErrorCode.CONFLICT, "请等待当前轮完成并刷新交付结果", status_code=409)
    if not payload.accept and not payload.note.strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "请填写需要修改的内容", status_code=422)
    if db.scalar(select(AuditLog.id).where(AuditLog.action == "team.review", AuditLog.run_id == run.id)):
        raise AppError(ErrorCode.CONFLICT, "本轮已验收或退回，请刷新后查看", status_code=409)
    if payload.accept and db.scalar(
        select(Run.id).where(Run.parent_run_id == run.id, Run.status != "succeeded").limit(1)
    ):
        raise AppError(ErrorCode.CONFLICT, "存在未完成的成员任务，请先处理或退回修改", status_code=409)
    detail = {"accept": payload.accept, "note": payload.note.strip()}
    if payload.accept:
        board = team_board(team_id, session_id, principal, db)
        profile = team_profile(db, team_id, principal.key_id)
        # Only approved, visible work contributes to the notebook. Never copy model prose.
        roles = list(dict.fromkeys(m["role"] or m["name"] for m in board["members"]))
        summary = "已验收 · " + "、".join(roles[:8])
        if board["files"]:
            summary += " · 交付 " + "、".join(board["files"][:8])
        if detail["note"]:
            summary += " · 验收意见 " + payload.note.strip()[:300]
        summary = " ".join(summary.split())[:600]
        if (roles or board["files"] or detail["note"]) and summary not in profile.memory.splitlines():
            updated = (profile.memory + "\n" + summary).strip()
            if len(updated) <= 4000:
                profile.memory = updated
                db.add(profile)
                detail["memory_saved"] = True
    AuditService(db).record(
        action="team.review",
        resource=f"team:{team_id}",
        actor=principal_actor(principal),
        run_id=run.id,
        decision="allow" if payload.accept else "deny",
        detail=detail,
    )
    db.commit()
    return detail
