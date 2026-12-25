"""Private versioned canvas. The client must reconcile conflicts explicitly."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.result import affected_rows
from app.db.session import get_db
from app.models.entities import CanvasRevision, CanvasWorkspace, Conversation
from app.services.governance import abac

router = APIRouter(prefix="/conversations/{conversation_id}/canvas")


class CanvasFile(BaseModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[^/\\\x00-\x1f]+$")
    text: str = Field(max_length=500000)


class Snapshot(BaseModel):
    revision: int = Field(ge=0)
    files: list[CanvasFile] = Field(max_length=20)

    @model_validator(mode="after")
    def validate_files(self):
        names = {f.name.strip().casefold() for f in self.files}
        if (
            len(names) != len(self.files)
            or not names.isdisjoint({"", ".", ".."})
            or sum(len(f.text) for f in self.files) > 1000000
        ):
            raise ValueError("Invalid file names or canvas too large")
        return self


def identity(db, principal, cid):
    chat = get_or_404(db, Conversation, cid, "Conversation")
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=chat)
    owner = "user:" + principal.user_id if principal.user_id else "key:" + principal.key_id
    return {"tenant_id": principal.tenant_id, "owner": owner, "conversation_id": cid}


@router.get("", response_model=Snapshot)
def read_canvas(
    conversation_id: str, principal: Principal = Depends(require_permission(READ)), db: Session = Depends(get_db)
):
    row = db.scalar(select(CanvasWorkspace).filter_by(**identity(db, principal, conversation_id)))
    return Snapshot(revision=row.revision, files=row.files) if row else Snapshot(revision=0, files=[])


@router.get("/history", response_model=list[int])
def canvas_history(
    conversation_id: str, principal: Principal = Depends(require_permission(READ)), db: Session = Depends(get_db)
):
    keys = identity(db, principal, conversation_id)
    return list(
        db.scalars(select(CanvasRevision.revision).filter_by(**keys).order_by(CanvasRevision.revision.desc()))
    )


@router.get("/history/{revision}", response_model=Snapshot)
def canvas_revision(
    conversation_id: str,
    revision: int,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    keys = identity(db, principal, conversation_id)
    row = get_or_404(db, CanvasRevision, {**keys, "revision": revision}, "Canvas revision")
    return Snapshot(revision=row.revision, files=row.files)


@router.put("", response_model=Snapshot)
def save_canvas(
    conversation_id: str,
    payload: Snapshot,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    keys = identity(db, principal, conversation_id)
    files = [f.model_dump() for f in payload.files]
    conflict = AppError(ErrorCode.CONFLICT, "画布已在其他设备修改，请保留本地副本后重新加载", status_code=409)
    try:
        if payload.revision == 0:
            db.add(CanvasWorkspace(**keys, files=files, revision=1))
        else:
            previous = db.scalar(select(CanvasWorkspace.files).filter_by(**keys, revision=payload.revision))
            if previous is None:
                raise conflict
            changed = db.execute(
                update(CanvasWorkspace)
                .filter_by(**keys, revision=payload.revision)
                .values(files=files, revision=payload.revision + 1)
            )
            if affected_rows(changed) != 1:
                raise conflict
            db.add(CanvasRevision(**keys, revision=payload.revision, files=previous))
            db.execute(
                delete(CanvasRevision).filter_by(**keys).where(CanvasRevision.revision <= payload.revision - 20)
            )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise conflict from exc
    return Snapshot(revision=payload.revision + 1, files=payload.files)
