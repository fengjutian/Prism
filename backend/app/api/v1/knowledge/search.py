from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.security import READ, Principal
from app.db.session import get_db
from app.services.artifacts.workspace_search import SearchHit, search_workspace

router = APIRouter(prefix="/api/v1", tags=["search"])

# 查询长度边界：太短会命中一切，太长没有意义。
# 写成常量而不是内联在注解里，是为了让测试能直接断言这两个数——
# 内联的话改边界不会有任何测试报警。
MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 100


@router.get("/search", response_model=list[SearchHit])
def search(
    q: Annotated[
        str,
        Query(),
        StringConstraints(
            strip_whitespace=True, min_length=MIN_QUERY_LENGTH, max_length=MAX_QUERY_LENGTH
        ),
    ],
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return search_workspace(db, q, _principal)
