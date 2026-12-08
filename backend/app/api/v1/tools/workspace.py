"""智能体工作目录（桌面端选中的那个文件夹）的只读浏览接口。

## 为什么单独做一层

`产物` 索引只覆盖隔离执行器写进 `output/` 的文件；但用户脑子里的「产物」
常常是**工作目录里现有的东西**（`assets/`、`reference/`、`base.txt` …）。
这些文件既不进产物索引，也没法从界面上看到，于是「产物」看起来是空的。

这一层把授权目录以只读方式暴露给界面：列目录、看图片、下载。
安全边界完全复用工具通道（`services/tooling/local_directory.py`）：

- 只接受相对路径，`..` / 盘符 / 设备名一律拒绝；
- 不跟随符号链接与目录联接；
- 授权快照（`local_directory_grant_key`）必须和 Agent 记录的一致，
  也就是「用户在桌面上选的那个文件夹」没被换掉；
- 只放行位图内联，其他格式一律 attachment，避免把用户可控内容
  当成 HTML 渲染在平台 origin 下。

接口只读：写文件仍然只能走工具调用（会进审计）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.contracts import CONFLICT_ERRORS
from app.api.deps import require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.db.session import get_db
from app.models.entities import Agent
from app.services.governance import abac
from app.services.tooling.local_directory import (
    _directory_snapshot,
    local_directory_grant_key,
    read_local_bytes,
)
from app.services.tooling.local_directory_tree import list_local_directory

router = APIRouter()

#: 能内联给浏览器看的图片类型。SVG 不在此列（能带脚本）。
INLINE_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}


class WorkspaceEntryRead(BaseModel):
    """工作目录里的一项。`path` 是相对授权目录的路径，用 `/` 分隔。"""

    name: str
    path: str
    type: Literal["dir", "file"] = Field(description="目录还是文件")
    size: int | None = Field(default=None, description="文件字节数；目录为空")
    modified_at: str | None = Field(default=None, description="最后修改时间（UTC ISO8601）")


class WorkspaceListingRead(BaseModel):
    """一层目录的内容（不递归）。"""

    root: str = Field(description="授权目录的显示名")
    path: str = Field(description="当前目录的相对路径；`.` 表示根目录")
    entries: list[WorkspaceEntryRead]
    truncated: bool = Field(default=False, description="条目数超过上限，只返回了一部分")


def workspace_root() -> Path | None:
    """当前桌面端授权目录；没配置或已失效时返回 None。"""
    try:
        return _directory_snapshot()[0]
    except (OSError, ValueError):
        return None


def _workspace_agent(db: Session, principal: Principal, agent_id: str) -> Agent:
    """取出可浏览工作目录的 Agent；不满足条件就按最贴近的原因报错。"""
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise AppError(ErrorCode.NOT_FOUND, "Agent not found", status_code=404)
    abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    if agent.local_directory_access == "deny" or not agent.local_directory_grant_key:
        raise AppError(
            ErrorCode.POLICY_DENIED,
            "该 Agent 没有开启本地目录权限",
            status_code=403,
        )
    current = local_directory_grant_key()
    if current is None:
        raise AppError(
            ErrorCode.CONFLICT,
            "桌面端还没有选择工作文件夹",
            status_code=409,
        )
    if current != agent.local_directory_grant_key:
        raise AppError(
            ErrorCode.CONFLICT,
            "工作文件夹已变更，请在 Agent 设置里重新授权本地目录",
            status_code=409,
        )
    return agent


@router.get(
    "/agents/{agent_id}/workspace",
    response_model=WorkspaceListingRead,
    responses=CONFLICT_ERRORS,
)
def list_agent_workspace(
    agent_id: str,
    path: str = Query(default="", max_length=1024, description="相对路径；留空表示根目录"),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出工作目录的一层内容（文件夹在前，按名称排序）。"""
    _workspace_agent(db, _principal, agent_id)
    root = workspace_root()
    result = list_local_directory({"path": path or ".", "depth": 1})
    entries = sorted(
        result["entries"],
        key=lambda item: (item["type"] != "dir", item["name"].lower()),
    )
    return WorkspaceListingRead(
        root=root.name if root is not None else "",
        path=result["path"],
        entries=entries,
        truncated=result["truncated"],
    )


@router.get(
    "/agents/{agent_id}/workspace/content",
    response_class=Response,
    responses=CONFLICT_ERRORS,
)
def read_agent_workspace_file(
    agent_id: str,
    path: str = Query(min_length=1, max_length=1024),
    download: bool = Query(default=False, description="true 时强制附件下载"),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """读取工作目录里的一个文件。

    图片（png/jpg/jpeg/webp/gif/bmp）默认内联，界面可以直接当缩略图/大图渲染；
    其他格式与 `download=true` 一律 `application/octet-stream` + attachment。
    """
    agent = _workspace_agent(db, _principal, agent_id)
    filename = Path(path).name
    try:
        data = read_local_bytes(path, grant_key=agent.local_directory_grant_key or "")
    except AppError:
        raise
    media_type = INLINE_IMAGE_TYPES.get(Path(filename).suffix.lower())
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=30",
    }
    if media_type is None or download:
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(filename)}"
        return Response(
            content=data,
            media_type="application/octet-stream",
            headers=headers,
        )
    headers["Content-Disposition"] = f"inline; filename*=UTF-8''{quote(filename)}"
    return Response(content=data, media_type=media_type, headers=headers)
