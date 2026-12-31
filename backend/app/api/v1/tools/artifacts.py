"""产物：索引查询、下载、在线预览。

产物文件不在库里，只在 `ARTIFACT_DIR` 下有落地文件。所有返回都走
`application/octet-stream` + attachment，避免把用户可控内容当 HTML 在同一
origin 下渲染。
"""

from __future__ import annotations

import asyncio
import logging
import re
from io import BytesIO
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from prism_tools.engines.advanced.advanced_office import _office_pdf
from prism_tools.engines.inspection import inspect_xml
from prism_tools.engines.local import local_office
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.contracts import CONFLICT_ERRORS
from app.api.deps import principal_actor, require_permission
from app.api.helpers import count_rows
from app.api.pagination import PageParams
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import INVOKE_TOOLS, READ, Principal
from app.db.session import get_db
from app.models.entities import Run, ToolArtifact
from app.schemas.dto import (
    ArtifactPreviewRead,
    ErrorEnvelope,
    Page,
    ToolArtifactRead,
    as_read,
)
from app.services.artifacts import doc_edit
from app.services.artifacts.word_preview import preview_pdf_bytes
from app.services.artifacts.service import artifact_conversation_filter, artifact_storage_key, stored_path
from app.services.governance import abac, sensitivity, watermark
from app.services.tooling.office.deck.deck_preview import preview_copy

logger = logging.getLogger(__name__)
router = APIRouter()
_draft_slots = asyncio.Semaphore(2)
_draft_limit = 16 * 1024**2
_docx_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _draft_pdf(body: bytes) -> bytes:
    with ZipFile(local_office._source(body)) as archive:
        if "word/document.xml" not in archive.namelist() or (
            _docx_type + ".main+xml"
        ).encode() not in archive.read("[Content_Types].xml"):
            raise ValueError
    _, pdf = _office_pdf(".docx", body)
    if not pdf.startswith(b"%PDF-"):
        raise ValueError
    return pdf


@router.post("/artifacts/word/render-draft", response_class=Response, responses=CONFLICT_ERRORS)
async def preview_word_draft(
    request: Request, _principal: Principal = Depends(require_permission(INVOKE_TOOLS))
) -> Response:
    """Render a transient Word copy without creating a stored artifact."""
    error = "Word 预览转换失败，请检查文件或 LibreOffice。"
    if request.headers.get("content-type", "").split(";")[0].lower() != _docx_type:
        raise AppError(ErrorCode.VALIDATION_ERROR, error, status_code=415)
    async with _draft_slots:
        data = BytesIO()
        async for part in request.stream():
            if data.tell() + len(part) > _draft_limit:
                raise AppError(ErrorCode.VALIDATION_ERROR, error, status_code=413)
            data.write(part)
        try:
            pdf = await run_in_threadpool(_draft_pdf, data.getvalue())
        except Exception as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, error, status_code=422) from exc
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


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
    docx_only: bool = Query(default=False),
    filename: str | None = Query(default=None),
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
    if docx_only:
        conditions.append(ToolArtifact.path.ilike("%.docx"))
    if filename and (term := filename.strip()):
        if "/" in term or "\\" in term or "\x00" in term:
            conditions.append(False)
        else:
            path = func.lower(func.replace(ToolArtifact.path, "\\", "/"))
            conditions.append(path.regexp_match(re.escape(term.lower()) + r"[^/]*$"))
    return _artifact_page(db, _principal, page, conditions, (ToolArtifact.created_at.desc(), ToolArtifact.id))


@router.get("/artifacts/{artifact_id}/location", responses=CONFLICT_ERRORS)
def artifact_location(
    artifact_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> str | None:
    """Return only the relative storage key for the authorized artifact version."""
    return artifact_storage_key(_read_artifact(db, principal, artifact_id))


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
    preview_pdf: bool = False,
    preview_revisions: bool = False,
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
    suffix = Path(filename).suffix.lower()
    if preview_revisions:
        try:
            if preview_pdf or suffix != ".docx" or path.stat().st_size > 16 * 1024**2:
                raise ValueError
            changes = inspect_xml("word", "revisions", path.read_bytes())
        except Exception as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, "无法读取 Word 修订记录。", status_code=422) from exc
        headers.update({"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
        return JSONResponse(content={"changes": changes[:500], "total": len(changes)}, headers=headers)
    if preview_pdf:
        try:
            if suffix not in {".pptx", ".docx"} or path.stat().st_size > 16 * 1024**2:
                raise ValueError
            body = path.read_bytes()
            if suffix == ".docx":
                pdf = preview_pdf_bytes((principal.tenant_id, principal_actor(principal)), artifact.id, body)
            else:
                _, pdf = _office_pdf(suffix, preview_copy(body))
            if not pdf.startswith(b"%PDF-"):
                raise ValueError
        except Exception as exc:
            if suffix == ".docx":
                raise AppError(
                    ErrorCode.VALIDATION_ERROR, "Word 预览转换失败，请检查文件或 LibreOffice。", status_code=422
                ) from exc
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "PPT 预览转换失败，请检查文件或 LibreOffice。", status_code=422
            ) from exc
        embedded = watermark.embed_file(pdf, "preview.pdf", token)
        if embedded is not None:
            headers["X-Watermark-Embedded"] = "1"
        headers.update({"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
        return Response(content=embedded or pdf, media_type="application/pdf", headers=headers)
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
            f"暂不支持预览 {filename}（目前支持 .docx 与 .pptx）",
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
            "服务端缺少对应的文档转换依赖（python-docx / python-pptx）",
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
