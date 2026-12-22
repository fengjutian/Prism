"""A bounded server queue. Never replay a claimed item on crash, error or approval."""

import asyncio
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
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import SessionLocal, get_db
from app.models.entities import ChatOutbox, Conversation, Run
from app.schemas.dto import MessageCreate
from app.services.governance import abac

router = APIRouter(prefix="/conversations/{conversation_id}/outbox")
_workers: set[asyncio.Task] = set()


class Change(BaseModel):
    revision: int = Field(ge=0)
    action: Literal["add", "remove", "start", "pause", "acknowledge"]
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
    return view(db.get(ChatOutbox, identity(db, principal, conversation_id)))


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
    return {"revision": revision + 1, **data}
