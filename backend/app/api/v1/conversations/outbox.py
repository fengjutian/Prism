"""A bounded server queue. Never replay a claimed item on crash, error or approval."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.helpers import get_or_404
from app.api.v1.conversations.messages import send_message
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_key_id_var, principal_var
from app.core.security import READ, WRITE_AGENTS, Principal
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal, get_db
from app.models.entities import ChatOutbox, Conversation, Run
from app.schemas.dto import MessageCreate
from app.services.agents.collaboration.team_jobs import restored_principal
from app.services.governance import abac

router = APIRouter(prefix="/conversations/{conversation_id}/outbox")
_workers: set[asyncio.Task] = set()


class Change(BaseModel):
    revision: int = Field(ge=0)
    action: Literal["add", "remove", "start", "pause", "acknowledge", "schedule"]
    delay: int = Field(default=60, ge=10, le=86400)
    text: str = Field(default="", max_length=12000)
    item: str = ""


def identity(db, principal, cid):
    chat = get_or_404(db, Conversation, cid, "Conversation")
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=chat)
    return {"tenant_id": principal.tenant_id, "owner": principal.key_id, "conversation_id": cid}


def view(row):
    if not row:
        return {"revision": 0, "items": [], "paused": True, "running": "", "notice": ""}
    return {k: getattr(row, k) for k in ("revision", "items", "running", "paused", "notice")}


def public_queue(data):
    return {
        **data,
        "items": [{"id": i["id"], "text": i["text"]} for i in data["items"]],
        "due": (
            data["items"][0].get("_schedule", {}).get("due") if data["items"] and not data["paused"] else None
        ),
    }


def conflict():
    return AppError(ErrorCode.CONFLICT, "队列已变化，请刷新后重试", status_code=409)


def commit(db, key, revision, **values):
    try:
        if not revision:
            db.add(ChatOutbox(**key, revision=1, **values))
        else:
            query = update(ChatOutbox).filter_by(**key, revision=revision).values(revision=revision + 1, **values)
            if db.execute(query).rowcount != 1:
                raise conflict()
        db.commit()
        db.expire_all()
    except IntegrityError as exc:
        db.rollback()
        raise conflict() from exc


def active(db, key):
    return db.scalar(
        select(Run.id)
        .where(
            Run.conversation_id == key["conversation_id"],
            Run.status.in_(["running", "waiting_approval", "pending_approval"]),
        )
        .limit(1)
    )


async def drain(key, principal, batch):
    for item in batch:
        note = ""
        with SessionLocal() as db:
            row = db.get(ChatOutbox, key)
            if not row or row.running != item["id"]:
                return
            try:
                response = Response()
                await send_message(
                    key["conversation_id"], MessageCreate(content=item["text"]), response, principal, db
                )
                if response.status_code == 202:
                    note = "等待审批，请先处理当前任务。"
            except (Exception, asyncio.CancelledError):
                db.rollback()
                note = "本次执行中断或失败。请核对会话后手动处理，不会自动重发。"
        with SessionLocal() as db:
            for _ in range(5):
                row = db.get(ChatOutbox, key)
                if not row or row.running != item["id"]:
                    return
                pending = row.items if note else row.items[1:]
                proceed = (
                    not note
                    and not row.paused
                    and pending
                    and any(i["id"] == pending[0]["id"] for i in batch)
                    and not active(db, key)
                )
                try:
                    commit(
                        db,
                        key,
                        row.revision,
                        items=pending,
                        paused=not proceed,
                        running=pending[0]["id"] if proceed else "",
                        notice=note,
                    )
                    break
                except AppError:
                    db.rollback()
            else:
                return
            if not proceed:
                return


@router.get("")
def read_queue(
    conversation_id: str, principal: Principal = Depends(require_permission(READ)), db: Session = Depends(get_db)
):
    return public_queue(view(db.get(ChatOutbox, identity(db, principal, conversation_id))))


@router.post("")
async def edit_queue(
    conversation_id: str,
    payload: Change,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    key = identity(db, principal, conversation_id)
    data = view(db.get(ChatOutbox, key))
    revision = data.pop("revision")
    if revision != payload.revision:
        raise conflict()
    items = list(data["items"])
    action = payload.action
    if items and items[0].get("_schedule") and not data["paused"] and action != "pause":
        raise conflict()
    if action == "add":
        if len(items) >= 20 or not payload.text.strip():
            raise AppError(ErrorCode.VALIDATION_ERROR, "需要文本，最多 20 条", status_code=422)
        items.append({"id": uuid4().hex, "text": payload.text.strip()})
    elif action == "remove":
        if data["running"] or data["notice"]:
            raise conflict()
        items = [i for i in items if i["id"] != payload.item]
    elif action == "pause":
        data["paused"] = True
        if items and not data["running"]:
            items[0] = {k: v for k, v in items[0].items() if k != "_schedule"}
    elif action == "schedule":
        if not items or data["running"] or data["notice"]:
            raise conflict()
        if principal.auth_method not in ("none", "password", "api_key"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "当前登录方式不支持定时执行", status_code=422)
        now = datetime.now(UTC)
        items[0] = {
            **items[0],
            "_schedule": {
                "due": now.timestamp() + payload.delay,
                "created": now.isoformat(),
                "method": principal.auth_method,
                "user_id": principal.user_id or "",
            },
        }
        data["paused"] = False
    elif action == "acknowledge":
        if (
            active(db, key)
            or any(not t.done() and t.get_name() == str(key) for t in _workers)
            or not items
            or not (data["notice"] or data["running"])
            or payload.item != items[0]["id"]
        ):
            raise conflict()
        items = items[1:]
        data.update(running="", notice="", paused=True)
    else:
        if not items or data["running"] or data["notice"] or active(db, key):
            raise conflict()
        data.update(running=items[0]["id"], paused=False)
    data["items"] = items
    commit(db, key, revision, **data)
    if action == "start":
        worker = asyncio.create_task(drain(key, principal, items), name=str(key))
        _workers.add(worker)
        worker.add_done_callback(_workers.discard)
    return public_queue({"revision": revision + 1, **data})


async def dispatch_due(key):
    token = set_tenant(key["tenant_id"])
    try:
        with SessionLocal() as db:
            row = db.get(ChatOutbox, key)
            if not row or row.running or row.paused or row.notice or not row.items:
                return
            schedule = row.items[0].get("_schedule")
            if not schedule or schedule["due"] > datetime.now(UTC).timestamp() or active(db, key):
                return
            batch = list(row.items)
            batch[0] = {k: v for k, v in batch[0].items() if k != "_schedule"}
            owner = SimpleNamespace(
                tenant_id=row.tenant_id,
                key_id=row.owner,
                created_at=datetime.fromisoformat(schedule["created"]),
                method=schedule["method"],
                user_id=schedule["user_id"],
            )
            try:
                principal = restored_principal(db, owner)
                if (
                    not principal
                    or not principal.can(WRITE_AGENTS)
                    or identity(db, principal, row.conversation_id) != key
                ):
                    raise conflict()
            except AppError:
                commit(db, key, row.revision, paused=True, items=batch)
                return
            commit(db, key, row.revision, running=batch[0]["id"], items=batch)
        p = principal_var.set(principal)
        k = principal_key_id_var.set(principal.key_id)
        try:
            await drain(key, principal, batch)
        finally:
            principal_var.reset(p)
            principal_key_id_var.reset(k)
    except AppError:
        return
    finally:
        reset_tenant(token)


def schedule_due():
    with SessionLocal() as db:
        rows = db.execute(
            select(ChatOutbox.tenant_id, ChatOutbox.owner, ChatOutbox.conversation_id)
            .where(
                ChatOutbox.paused.is_(False),
                ChatOutbox.running == "",
                ChatOutbox.notice == "",
                ChatOutbox.items[0]["_schedule"]["due"].as_float() <= datetime.now(UTC).timestamp(),
            )
            .execution_options(include_all_tenants=True)
            .limit(32)
        ).all()
    for tenant, owner, cid in rows:
        key = {"tenant_id": tenant, "owner": owner, "conversation_id": cid}
        task = asyncio.create_task(dispatch_due(key), name=str(key))
        _workers.add(task)
        task.add_done_callback(_workers.discard)
