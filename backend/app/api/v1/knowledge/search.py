from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.security import READ, Principal
from app.db.session import get_db
from app.services.artifacts.workspace_search import SearchHit, search_messages, search_workspace

router = APIRouter(prefix="/api/v1", tags=["search"])

# 查询长度边界：太短会命中一切，太长没有意义。
# 写成常量而不是内联在注解里，是为了让测试能直接断言这两个数——
# 内联的话改边界不会有任何测试报警。
MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 100


@router.get("/agents/{agent_id}/messages/search", response_model=list[SearchHit])
def search_agent_messages(
    agent_id: str,
    q: Annotated[
        str, Query(), StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUERY_LENGTH)
    ],
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """按时间倒序搜索当前 Agent 的可见会话正文，每页 25 条。"""
    return search_messages(db, q, principal, agent_id, offset)


@router.get("/search", response_model=list[SearchHit])
def search(
    q: Annotated[
        str,
        Query(),
        StringConstraints(strip_whitespace=True, min_length=MIN_QUERY_LENGTH, max_length=MAX_QUERY_LENGTH),
    ],
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return search_workspace(db, q, _principal)
