from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.security import READ, Principal
from app.db.session import get_db
from app.services.workspace_search import SearchHit, search_workspace

router = APIRouter(prefix="/api/v1", tags=["search"])


@router.get("/search", response_model=list[SearchHit])
def search(
    q: Annotated[str, Query(), StringConstraints(strip_whitespace=True, min_length=2, max_length=100)],
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return search_workspace(db, q)
