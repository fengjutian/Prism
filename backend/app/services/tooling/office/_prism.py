"""prism-tools 引擎与后端之间的桥。

`packages/prism-tools` 是与宿主无关的引擎层：它不认识后端的错误契约，
也不认识后端的目录授权与 OCR 配置。宿主侧在这里补上这三样：

1. **错误翻译**：prism 的 `AppError` 换成后端的 `AppError`。不翻译的话，
   具体文案（比如「创建加密 ZIP 请使用可打印 ASCII 密码」）会掉进兜底分支，
   被换成一句笼统的「处理失败，请检查文件格式、大小、页码或操作参数」。
2. **读取注入**：引擎要的是 `reader(path) -> bytes`，后端给的是带授权校验的
   `read_local_bytes(path, grant_key=...)`——授权判断必须留在宿主侧。
3. **OCR 注入**：引擎默认用包内的 rapidocr，宿主则用自己配置的 provider
   （可能是 pytesseract，也可能被显式关闭）。

引擎实现只有一份，在 prism-tools 里；`app/services/tooling/office/` 下的
同名模块只是适配层，不要在这里重新实现一遍逻辑——两边各写一份的年代，
已经因为「改了一边另一边没跟上」出过行为漂移。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from prism_tools.engines.shared import support as prism_support

from app.core.errors import AppError, ErrorCode
from app.services.tooling.workspace.local_directory import read_local_bytes

#: prism 的错误码 → 后端对外契约里的错误码。
#: 客户端按后端契约分支，所以映射必须落在后端这一侧。
#: 注意 prism 的 `VALIDATION_ERROR` 映射回后端的 `VALIDATION_ERROR`（而不是
#: `TOOL_ARGUMENTS_INVALID`）：office 这一层的参数问题历来用的是前者，
#: 换成后者会改掉对外契约里的错误码。
_CODES = {
    prism_support.ErrorCode.VALIDATION_ERROR: ErrorCode.VALIDATION_ERROR,
    prism_support.ErrorCode.TOOL_EXECUTION_FAILED: ErrorCode.TOOL_EXECUTION_FAILED,
    prism_support.ErrorCode.TOOL_TIMEOUT: ErrorCode.TOOL_TIMEOUT,
}


def translate(exc: prism_support.AppError) -> AppError:
    """把 prism 的错误换成后端的错误，保留文案、状态码与细节。"""
    return AppError(
        _CODES.get(exc.code, ErrorCode.TOOL_EXECUTION_FAILED),
        exc.message,
        status_code=exc.status_code,
        details=exc.details,
    )


def call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """调用 prism 引擎，并把它抛出的错误翻译成后端契约。"""
    try:
        return fn(*args, **kwargs)
    except prism_support.AppError as exc:
        raise translate(exc) from exc


def reader(grant_key: str) -> Callable[[str], bytes]:
    """把后端的目录授权读取包装成引擎要的 `reader(path) -> bytes`。"""

    def read(path: str) -> bytes:
        return read_local_bytes(path, grant_key=grant_key)

    return read
