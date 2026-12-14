"""工具调用记录与产物：索引查询、下载、在线预览。

产物文件不在库里，只在 `ARTIFACT_DIR` 下有落地文件。所有返回都走
`application/octet-stream` + attachment，避免把用户可控内容当 HTML 在同一
origin 下渲染。
"""

from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.orm import Session

from app.api.contracts import CONFLICT_ERRORS
from app.api.deps import principal_actor, require_permission
from app.api.helpers import count_rows
from app.api.pagination import PageParams
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.db.session import get_db
from app.models.entities import Agent, Conversation, Run, ToolArtifact, ToolInvocation
from app.schemas.dto import (
    ArtifactPreviewRead,
    ErrorEnvelope,
    Page,
    ToolArtifactRead,
    ToolInvocationRead,
    as_read,
)
from app.services.artifacts import doc_edit
from app.services.artifacts.service import artifact_conversation_filter, stored_path
from app.services.governance import abac, sensitivity, watermark

logger = logging.getLogger(__name__)
router = APIRouter()

#: 界面可以直接内联渲染的图片类型。
#: 只放位图：SVG 能带脚本，内联在平台 origin 下等于把 XSS 的入口交出去，
#: 所以它和别的不可预览格式一样只能走下载。
INLINE_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}


def _artifact_page(db: Session, principal: Principal, page: PageParams, conditions, order_by):
    conditions = [*conditions, *artifact_conversation_filter(db, principal)]
    statement = select(ToolArtifact).where(*conditions).order_by(*order_by)
    # 分级开启时也要全量过滤：产物带级别，先分页再过滤会漏出高敏文件。
    if sensitivity.enabled() or abac.has_rules(db, resource_type="artifact"):
        visible = abac.visible(
            db,
            principal,
            action="read",
            resource_type="artifact",
            items=db.scalars(statement),
        )
        return Page[ToolArtifactRead](
            items=visible[page.offset : page.offset + page.limit],
            total=len(visible),
            limit=page.limit,
            offset=page.offset,
        )
    total = count_rows(db, ToolArtifact, *conditions)
    items = db.scalars(statement.limit(page.limit).offset(page.offset)).all()
    return Page[ToolArtifactRead](
        items=as_read(ToolArtifactRead, items), total=total, limit=page.limit, offset=page.offset
    )


def _read_artifact(db: Session, principal: Principal, artifact_id: str) -> ToolArtifact:
    artifact = db.scalar(
        select(ToolArtifact).where(
            ToolArtifact.id == artifact_id,
            *artifact_conversation_filter(db, principal),
        )
    )
    if artifact is None:
        raise AppError(ErrorCode.NOT_FOUND, "Artifact not found", status_code=404)
    abac.enforce(db, principal, action="read", resource_type="artifact", resource=artifact)
    return artifact


def _invocation_visibility(db: Session, principal: Principal):
    if (
        not settings.abac_enabled
        or principal.platform_admin
        or (principal.role == "admin" and settings.abac_admin_bypass)
    ):
        return ()

    rules = abac.load_rules(db, resource_type="agent", action="read")
    conversation_filter = abac.conversation_read_filter(db, principal, Conversation.id)
    if not rules and not conversation_filter:
        return ()

    conditions: list[ColumnElement[bool]] = []
    if rules:
        visible_agent_ids = [
            agent.id
            for agent in db.scalars(select(Agent))
            if abac.decide(
                db, principal, action="read", resource_type="agent", resource=agent, rules=rules
            ).allowed
        ]
        conditions.append(ToolInvocation.agent_id.in_(visible_agent_ids))
    visible_conversation = select(Conversation.id).where(
        Conversation.id == ToolInvocation.conversation_id,
        Conversation.tenant_id == ToolInvocation.tenant_id,
        Conversation.agent_id == ToolInvocation.agent_id,
        *conversation_filter,
    )
    conditions.append(or_(ToolInvocation.conversation_id.is_(None), visible_conversation.exists()))
    return conditions


@router.get("/tool-invocations", response_model=Page[ToolInvocationRead])
def list_tool_invocations(
    run_id: str | None = Query(default=None),
    tool_name: str | None = Query(default=None),
    page: PageParams = Depends(),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    conditions = list(_invocation_visibility(db, _principal))
    if run_id:
        conditions.append(ToolInvocation.run_id == run_id)
    if tool_name:
        conditions.append(ToolInvocation.tool_name == tool_name)

    total = count_rows(db, ToolInvocation, *conditions)
    statement = select(ToolInvocation)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(ToolInvocation.started_at.desc(), ToolInvocation.id)
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    return Page[ToolInvocationRead](
        items=as_read(ToolInvocationRead, items), total=total, limit=page.limit, offset=page.offset
    )


@router.get(
    "/tool-invocations/{invocation_id}/artifacts",
    response_model=Page[ToolArtifactRead],
    responses=CONFLICT_ERRORS,
)
def list_tool_artifacts(
    invocation_id: str,
    page: PageParams = Depends(),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出一次调用的产物索引（不返回文件内容）。"""
    invocation = db.scalar(
        select(ToolInvocation.id).where(
            ToolInvocation.id == invocation_id,
            *_invocation_visibility(db, _principal),
        )
    )
    if invocation is None:
        raise AppError(ErrorCode.NOT_FOUND, "ToolInvocation not found", status_code=404)

    conditions = [ToolArtifact.invocation_id == invocation_id]
    return _artifact_page(db, _principal, page, conditions, (ToolArtifact.path, ToolArtifact.id))


@router.get(
    "/artifacts",
    response_model=Page[ToolArtifactRead],
    responses=CONFLICT_ERRORS,
)
def list_artifacts(
    run_id: str | None = Query(default=None),
    conversation_id: str | None = Query(default=None),
    agent_id: str | None = Query(default=None),
    tool_name: str | None = Query(default=None),
    page: PageParams = Depends(),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出本租户的产物索引（不返回文件内容）。

    租户隔离由 ORM 强制过滤（`ToolArtifact` 是 `TenantScoped`），
    所以这个接口天然看不到别人的产物。

    `agent_id` 按「产出它的那次运行属于哪个 Agent」过滤：产物表本身没有
    agent 列（一次调用只记 invocation / run），所以要借 `Run` 反查。
    界面上的「该智能体目录下的全部产物」就是这一层——它跨会话，
    与 `conversation_id` 的会话视角是两条正交的入口。
    """
    conditions = []
    if run_id:
        conditions.append(ToolArtifact.run_id == run_id)
    if conversation_id:
        conditions.append(
            ToolArtifact.run_id.in_(
                select(Run.id).where(
                    Run.conversation_id == conversation_id,
                    Run.tenant_id == ToolArtifact.tenant_id,
                )
            )
        )
    if agent_id:
        conditions.append(
            ToolArtifact.run_id.in_(
                select(Run.id).where(
                    Run.agent_id == agent_id,
                    Run.tenant_id == ToolArtifact.tenant_id,
                )
            )
        )
    if tool_name:
        conditions.append(ToolArtifact.tool_name == tool_name)
    return _artifact_page(db, _principal, page, conditions, (ToolArtifact.created_at.desc(), ToolArtifact.id))


@router.get("/artifacts/{artifact_id}", response_model=ToolArtifactRead, responses=CONFLICT_ERRORS)
def get_artifact(
    artifact_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return _read_artifact(db, _principal, artifact_id)


@router.get(
    "/artifacts/{artifact_id}/download",
    response_class=FileResponse,
    responses={404: {"model": ErrorEnvelope, "description": "产物不存在"}},
)
def download_artifact(
    artifact_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """下载产物文件。

    始终以 `application/octet-stream` + attachment 返回，避免把用户可控内容
    当 HTML 在同一 origin 下渲染。

    数据分级（V0.5）：L4 默认禁止下载（平台内预览仍然允许），L3 起每次下载留审计。
    响应头带 `X-Content-Sensitivity`，让客户侧网关也能据此做识别。
    """
    artifact = _read_artifact(db, principal, artifact_id)
    path = stored_path(artifact)
    if path is None:
        raise AppError(
            ErrorCode.ARTIFACT_NOT_FOUND,
            "产物文件不存在或已被清理",
            status_code=404,
        )
    level = sensitivity.guard_download(
        db,
        resource_type="artifact",
        resource_id=artifact.id,
        level=artifact.sensitivity,
        what="产物",
    )
    token = watermark.build_token(
        tenant_id=principal.tenant_id,
        actor=principal_actor(principal),
        resource=f"artifact:{artifact.id}",
        level=level,
    )
    filename = Path(artifact.path).name
    headers = {"X-Content-Sensitivity": level, watermark.HEADER: token}
    try:
        if path.stat().st_size <= settings.watermark_embed_max_bytes:
            embedded = watermark.embed_file(path.read_bytes(), filename, token)
            if embedded is not None:
                headers["X-Watermark-Embedded"] = "1"
                headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(filename)}"
                return Response(
                    content=embedded,
                    media_type="application/octet-stream",
                    headers=headers,
                )
    except OSError as exc:
        logger.warning(
            "Artifact watermark embedding failed; trying file download",
            extra={"fields": {"artifact_id": artifact.id, "error_type": type(exc).__name__, "errno": exc.errno}},
        )
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=filename,
        headers=headers,
    )


@router.get(
    "/artifacts/{artifact_id}/preview",
    response_model=ArtifactPreviewRead,
    responses={404: {"model": ErrorEnvelope, "description": "产物不存在"}},
)
def preview_artifact(
    artifact_id: str,
    response: Response,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """把产物转成 Markdown，给界面做在线预览。

    当前只支持 Word（.docx）。服务端没装 python-docx 时返回 422 而不是 500——
    「装个依赖就好了」不该以崩溃的形式出现。

    预览属于平台内受控查看：L4 也允许，但不写下载审计（没有文件离开平台）。
    """
    artifact = _read_artifact(db, _principal, artifact_id)
    response.headers["X-Content-Sensitivity"] = sensitivity.effective(artifact.sensitivity)
    path = stored_path(artifact)
    if path is None:
        raise AppError(
            ErrorCode.ARTIFACT_NOT_FOUND,
            "产物文件不存在或已被清理",
            status_code=404,
        )
    filename = Path(artifact.path).name
    if not doc_edit.is_previewable(filename):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"暂不支持预览 {filename}（目前支持 Word 文档 .docx）",
            status_code=422,
        )
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise AppError(ErrorCode.ARTIFACT_NOT_FOUND, "产物文件读不出来", status_code=404) from exc
    try:
        markdown = doc_edit.preview_markdown(data, filename)
    except doc_edit.DocConversionError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"文档转换失败：{exc}", status_code=422) from exc
    if markdown is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "服务端缺少 python-docx，无法预览 Word 文档",
            status_code=422,
        )
    return ArtifactPreviewRead(
        artifact_id=artifact.id,
        filename=filename,
        format=Path(filename).suffix.lstrip(".").lower(),
        markdown=markdown,
    )


@router.get(
    "/artifacts/{artifact_id}/content",
    response_class=FileResponse,
    responses={
        404: {"model": ErrorEnvelope, "description": "产物不存在"},
        422: {"model": ErrorEnvelope, "description": "该格式不支持内联预览"},
    },
)
def read_artifact_content(
    artifact_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """内联读取图片产物，给界面做缩略图和大图预览。

    和 `/download` 的区别只有两点：`Content-Type` 是真实图片类型、
    `Content-Disposition` 是 `inline`。因此界面不需要先把文件存到磁盘；
    但也意味着响应体会被浏览器当场解码，所以只放行位图（见 `INLINE_IMAGE_TYPES`），
    SVG 这类能执行脚本的格式继续走下载。

    数据分级：内联预览属于平台内受控查看，和 Word 预览一致——L4 也允许，
    不写下载审计（下载走 `/download`，那边才有 `guard_download`）。
    """
    artifact = _read_artifact(db, principal, artifact_id)
    path = stored_path(artifact)
    if path is None:
        raise AppError(
            ErrorCode.ARTIFACT_NOT_FOUND,
            "产物文件不存在或已被清理",
            status_code=404,
        )
    filename = Path(artifact.path).name
    media_type = INLINE_IMAGE_TYPES.get(Path(filename).suffix.lower())
    if media_type is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"{filename} 不能内联预览（图片会直接显示，其它格式请下载）",
            status_code=422,
        )
    return FileResponse(
        path,
        media_type=media_type,
        headers={
            "X-Content-Sensitivity": sensitivity.effective(artifact.sensitivity),
            # 别让浏览器把响应体嗅探成 HTML：内容和类型都由租户决定。
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "private, max-age=60",
        },
    )
