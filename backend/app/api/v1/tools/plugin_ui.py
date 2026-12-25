"""插件自带前端的静态资源。

**只读、只出 `ui/` 子树、只出白名单类型。** 插件目录里还有 `main.py` 与清单，
那些是宿主配置，不该因为「插件有界面」就变成可下载的静态文件。

为什么不直接把目录挂成 StaticFiles：`StaticFiles` 接受任意路径且不区分扩展名，
而这里需要的恰好是「越界即 404、类型不认识即 404」。三条约束写成一次显式校验，
比在挂载参数里绕更不容易被后来的改动绕过。

认证走常规的 `read:tools`：前端用带 token 的 `fetch` 取文本，再以 blob 形式
`import()`，所以模块必须是**单文件 ESM**（相对 import 在 blob 里没有基址，
会直接失败并被前端的 error boundary 兜住）。这条约束写在
`docs/features/tools/plugin-protocol.md` §3.8。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from app.api.deps import get_principal, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.services.plugins.discovery import find_package

router = APIRouter(
    prefix="/api/v1",
    tags=["tools"],
    dependencies=[Depends(get_principal)],
)

# 只出这几种。清单里写的 `ui.entry` 必须落在这里面，否则装得进去、打不开。
MEDIA_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".woff2": "font/woff2",
}

# 单个资源上限。插件前端是代码，不是数据集；超过就是打错了包。
MAX_ASSET_BYTES = 8 * 1024 * 1024

# 插件前端的根目录，相对于插件目录。
UI_ROOT = "ui"


def _resolve_asset(plugin_dir, path: str):
    """把 URL 里的路径解析成 `ui/` 下的一个真实文件。

    任何一步不成立都返回 None：非法路径、越界、目录、符号链接外逃。
    """
    raw = (path or "").replace("\\", "/")
    if not raw or raw.startswith("/") or ":" in raw:
        return None
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None

    root = (plugin_dir / UI_ROOT).resolve()
    target = (root.joinpath(*parts)).resolve()
    # resolve() 已经把符号链接展开，所以这一条同时挡住了「链接指向目录外」。
    if target != root and root not in target.parents:
        return None
    if not target.is_file():
        return None
    return target


@router.get("/tools/plugins/{name}/ui/{path:path}")
def get_plugin_ui_asset(
    name: str,
    path: str,
    _principal: Principal = Depends(require_permission(READ)),
):
    """取插件前端的一个文件。读权限即可——界面资源不是执行能力。"""
    package = find_package(name)
    if package is None:
        raise AppError(ErrorCode.NOT_FOUND, f"插件 {name} 不在插件目录里", status_code=404)
    has_ui = bool(package.apps) or any(tool.ui_entry for tool in package.tools)
    if not has_ui:
        raise AppError(ErrorCode.NOT_FOUND, f"插件 {name} 没有自带前端", status_code=404)

    target = _resolve_asset(package.directory, path)
    if target is None:
        raise AppError(ErrorCode.NOT_FOUND, "资源不存在", status_code=404)

    media_type = MEDIA_TYPES.get(target.suffix.lower())
    if media_type is None:
        raise AppError(ErrorCode.NOT_FOUND, "不支持的文件类型", status_code=404)

    size = target.stat().st_size
    if size > MAX_ASSET_BYTES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件资源超过上限（{MAX_ASSET_BYTES // (1024 * 1024)} MB）",
            status_code=413,
        )

    return Response(
        content=target.read_bytes(),
        media_type=media_type,
        headers={
            # 浏览器不许猜类型：猜错会把 .map 当脚本执行。
            "X-Content-Type-Options": "nosniff",
            # 插件升级后文件名可能不变，长缓存会让人看到旧界面。
            "Cache-Control": "no-cache",
        },
    )
