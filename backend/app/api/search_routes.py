"""全局搜索接口。

放在单独模块而不是主路由里：搜索有自己的入参校验（关键词长度、范围）、
自己的结果信封，和会话/消息那套 CRUD 不是一回事。
"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_principal, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.db.session import get_db
from app.schemas.dto import ErrorEnvelope, SearchHitRead, SearchResponse
from app.services.search import DEFAULT_LIMIT, MAX_LIMIT, SCOPES, search

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
}

router = APIRouter(prefix="/api/v1", tags=["search"], dependencies=[Depends(get_principal)])


@router.get("/search", response_model=SearchResponse, responses=_ERRORS)
def global_search(
    q: str = Query(..., min_length=1, max_length=200, description="搜索词"),
    scope: str = Query("all", description=f"搜索范围：{'/'.join(SCOPES)}"),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """跨会话、消息、Agent、工具、知识库检索。

    只搜本租户的数据（ORM 层强制）。`truncated=true` 表示还有更多结果
    没显示，不会装作"这就是全部"。
    """
    if scope not in SCOPES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"未知搜索范围：{scope}；可用范围：{', '.join(SCOPES)}",
            status_code=422,
        )
    try:
        result = search(db, query=q, scope=scope, limit=limit)
    except ValueError as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, str(exc), status_code=422
        ) from exc
    return SearchResponse(
        query=result.query,
        hits=[SearchHitRead(**asdict(hit)) for hit in result.hits],
        total=result.total,
        truncated=result.truncated,
        limit=result.limit,
    )
