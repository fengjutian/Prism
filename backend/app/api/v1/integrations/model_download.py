"""本地模型下载与目录管理接口。

两组端点，**权限面不一样**：

| 端点 | 面向 | 权限 |
|---|---|---|
| 下载任务（列表 / 详情 / 排队 / 重试） | **本租户** | 读 `read`，写 `write:policy`（管理员） |
| 已装模型目录（列表 / 删除） | **机器级** | 平台超管 |

**为什么目录管理要平台超管**：Ollama 跑在这台机器上，已装模型是**全租户共享**的。
一个租户能看见（甚至删掉）别的租户正在用的模型，所以这类操作只给平台超管。

**为什么排队下载是租户级的**：下载任务是**这个租户**的记录——谁点的、
失败了谁重试、重试了几次，都是租户自己的事。任务表是 `TenantScoped`，
别的租户读不到（`app/db/tenancy.py` 在 ORM 层统一施加过滤）。

**HTTP 请求不等下载跑完**：拉一个模型可能几分钟，接口只负责排队
（见 `services/model_providers/download_jobs.py`）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import (
    get_db,
    principal_actor,
    require_permission,
    require_platform_admin,
)
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_POLICY, Principal
from app.models.entities import ModelDownloadJob
from app.schemas.dto import ErrorEnvelope
from app.services.audit.service import AuditService
from app.services.knowledge_base import onnx_catalog, onnx_download
from app.services.model_providers import ollama_manager
from app.services.model_providers.download_jobs import (
    JOB_FAILED,
    KIND_OLLAMA,
    KIND_ONNX,
    enqueue_download_job,
    get_download_job,
    list_download_jobs,
    require_enabled,
    retry_job,
)

router = APIRouter(prefix="/api/v1/model-downloads", tags=["model-downloads"])

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "功能未启用或任务不存在"},
    409: {"model": ErrorEnvelope, "description": "状态不允许（只能重试失败的任务）"},
    422: {"model": ErrorEnvelope, "description": "模型名或下载类型不合法"},
    502: {"model": ErrorEnvelope, "description": "模型下载源或 Ollama 服务不可用"},
}


class DownloadJobRead(BaseModel):
    id: str
    kind: str
    model_name: str
    status: str
    progress: int
    attempts: int
    error: str
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class DownloadJobInput(BaseModel):
    model_name: str = Field(min_length=1, max_length=200)
    # ollama / onnx。ONNX 只接受下方目录里的模型，不允许任意 URL。
    kind: str = Field(default=KIND_OLLAMA, max_length=20)


class OnnxDownloadFileRead(BaseModel):
    filename: str
    url: str
    size_bytes: int
    sha256: str = ""


class OnnxDownloadModelRead(BaseModel):
    name: str
    display_name: str
    description: str
    license: str
    size_bytes: int
    files: list[OnnxDownloadFileRead]


class InstalledModelRead(BaseModel):
    name: str
    size_bytes: int
    digest: str
    modified_at: str
    family: str
    parameter_size: str
    quantization_level: str


class OnnxModelRead(BaseModel):
    """ONNX 模型目录里的一项。

    `usable=False` 表示这个目录**不能**被选（`problems` 里逐条说明原因）——
    目录扫描不抛错，坏目录也要能看见，否则运维只会觉得「我明明放进去了」。
    """

    name: str
    directory: str
    model_path: str
    tokenizer_path: str
    size_bytes: int
    active: bool
    usable: bool
    problems: list[str]


def _job_read(job: ModelDownloadJob) -> DownloadJobRead:
    return DownloadJobRead(
        id=job.id,
        kind=job.kind,
        model_name=job.model_name,
        status=job.status,
        progress=job.progress,
        attempts=job.attempts,
        error=job.error,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


@router.get("", response_model=list[DownloadJobRead], responses=_ERRORS)
def list_model_downloads(
    kind: Annotated[str | None, Query(max_length=20)] = None,
    job_status: Annotated[str | None, Query(alias="status", max_length=20)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出**本租户**的下载任务，新的在前。"""
    require_enabled()
    rows = list_download_jobs(db, kind=kind, status=job_status, limit=limit)
    return [_job_read(row) for row in rows]


@router.post(
    "",
    response_model=DownloadJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ERRORS,
)
def create_model_download(
    payload: DownloadJobInput,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    """排队一个下载任务。

    **不等待下载跑完**：拉模型可能几分钟，HTTP 请求不能同步等
    （见 `services/model_providers/download_jobs.py` 的模块说明）。
    返回 202：任务已受理，完成与否看任务状态。
    """
    require_enabled()

    kind = (payload.kind or KIND_OLLAMA).strip().lower()
    if kind not in (KIND_OLLAMA, KIND_ONNX):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"暂不支持的下载类型：{payload.kind}",
            status_code=422,
        )
    if kind == KIND_ONNX:
        model_name = onnx_download.get_model(payload.model_name).name
    else:
        try:
            model_name = ollama_manager.validate_model_name(payload.model_name)
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from None

    job = enqueue_download_job(db, kind=kind, model_name=model_name)
    # 先取好响应体再提交：提交后 ORM 实例的属性会被过期，
    # 再读就要多发一次 SELECT（多开一个读事务）。
    body = _job_read(job)
    AuditService(db).record(
        action="model_download.enqueue",
        actor=principal_actor(principal),
        resource=f"model_download:{job.id}",
        decision="allow",
        reason="排队下载本地模型",
        detail={"kind": kind, "model_name": model_name},
    )
    db.commit()
    return body


@router.get("/onnx/catalog", response_model=list[OnnxDownloadModelRead], responses=_ERRORS)
def list_onnx_download_catalog(
    _principal: Principal = Depends(require_permission(READ)),
):
    """可一键下载的 ONNX 嵌入模型；只列经过挑选的目录项，不接受任意 URL。"""
    require_enabled()
    return [
        OnnxDownloadModelRead(
            name=model.name,
            display_name=model.display_name,
            description=model.description,
            license=model.license,
            size_bytes=model.size_bytes,
            files=[
                OnnxDownloadFileRead(
                    filename=item.filename,
                    url=item.url,
                    size_bytes=item.size_bytes,
                    sha256=item.sha256,
                )
                for item in model.files
            ],
        )
        for model in onnx_download.catalog()
    ]


@router.get("/{job_id}", response_model=DownloadJobRead, responses=_ERRORS)
def read_model_download(
    job_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """读一个下载任务。**别的租户读不到**（不存在一律 404）。"""
    require_enabled()
    job = get_download_job(db, job_id)
    if job is None:
        raise AppError(ErrorCode.NOT_FOUND, "下载任务不存在", status_code=404)
    return _job_read(job)


@router.post("/{job_id}/retry", response_model=DownloadJobRead, responses=_ERRORS)
def retry_model_download(
    job_id: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    """把失败的任务重新排队。

    **重试次数留着**（`attempts` 不清零）：连着失败三次的任务和第一次
    就失败的任务，性质不同。
    """
    require_enabled()
    job = get_download_job(db, job_id)
    if job is None:
        raise AppError(ErrorCode.NOT_FOUND, "下载任务不存在", status_code=404)
    if job.status != JOB_FAILED:
        raise AppError(
            ErrorCode.CONFLICT,
            "只有失败的任务可以重试",
            status_code=409,
        )
    retry_job(db, job)
    body = _job_read(job)
    AuditService(db).record(
        action="model_download.retry",
        actor=principal_actor(principal),
        resource=f"model_download:{job.id}",
        decision="allow",
        reason="重试模型下载",
        detail={"model_name": job.model_name, "attempts": job.attempts},
    )
    db.commit()
    return body


@router.get("/ollama/models", response_model=list[InstalledModelRead], responses=_ERRORS)
async def list_ollama_models(
    _principal: Principal = Depends(require_platform_admin),
):
    """已装模型目录（`GET /api/tags`）。

    **平台超管专用**：Ollama 跑在这台机器上，已装模型是全租户共享的。
    """
    require_enabled()
    models = await ollama_manager.list_installed_models()
    return [
        InstalledModelRead(
            name=model.name,
            size_bytes=model.size_bytes,
            digest=model.digest,
            modified_at=model.modified_at,
            family=model.family,
            parameter_size=model.parameter_size,
            quantization_level=model.quantization_level,
        )
        for model in models
    ]


@router.delete(
    "/ollama/models",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
async def delete_ollama_model(
    name: Annotated[str, Query(min_length=1, max_length=200)],
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """删除一个已装模型（`DELETE /api/delete`）。

    模型名走**查询参数**而不是路径参数：Ollama 的名字可能带 `/`
    （例如 `library/llama3`），放进路径会被当成多段路径。

    **平台超管专用**：删的是这台机器上的共享资源。
    """
    require_enabled()
    try:
        model_name = ollama_manager.validate_model_name(name)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from None

    await ollama_manager.delete_model(model_name)
    AuditService(db).record(
        action="model_download.delete",
        actor=principal_actor(principal),
        resource=f"ollama_model:{model_name}",
        decision="allow",
        reason="删除已装的 Ollama 模型",
        detail={"model_name": model_name},
    )
    db.commit()
    return None


def _onnx_read(model: onnx_catalog.OnnxModelInfo) -> OnnxModelRead:
    return OnnxModelRead(
        name=model.name,
        directory=str(model.directory),
        model_path=str(model.model_path),
        tokenizer_path=str(model.tokenizer_path),
        size_bytes=model.size_bytes,
        active=model.active,
        usable=model.usable,
        problems=list(model.problems),
    )


@router.get("/onnx/models", response_model=list[OnnxModelRead], responses=_ERRORS)
def list_onnx_models(
    _principal: Principal = Depends(require_platform_admin),
):
    """ONNX 模型目录（一个子目录 = 一个模型）。

    **平台超管专用**：模型文件落在这台机器上，是全租户共享的资源。
    **只读**：平台不提供下载（许可证由部署方确认，见
    `services/knowledge_base/onnx_catalog.py` 的模块说明）。
    """
    return [_onnx_read(model) for model in onnx_catalog.scan_models()]


@router.delete(
    "/onnx/models",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**_ERRORS, 409: {"model": ErrorEnvelope, "description": "该模型正在使用中"}},
)
def delete_onnx_model(
    name: Annotated[str, Query(min_length=1, max_length=64)],
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """删掉一个 ONNX 模型目录。

    路径参数换成查询参数，理由与 Ollama 那条一致（名字里可能有 `.`，也可能
    以后允许 `/`）。**正在使用的模型拒绝删除**（409）：删掉它，下一次检索会
    直接 424，而现场表现是「知识库突然检索不了」。
    """
    freed = onnx_catalog.delete_model(name)
    AuditService(db).record(
        action="model_download.delete",
        actor=principal_actor(principal),
        resource=f"onnx_model:{name}",
        decision="allow",
        reason="删除本地 ONNX 模型目录",
        detail={"model_name": name, "freed_bytes": freed},
    )
    db.commit()
    return None
