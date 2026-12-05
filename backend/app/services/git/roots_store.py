"""界面可配置的**允许的仓库目录**：持久化与校验。

与 `.env` 里的 `git_repository_roots` 是**并集**关系：

- `.env` 是运维的底线，界面**删不掉**它；
- 界面加进来的条目只写这个文件，随时可删。

为什么不塞进数据库：这个读点（渲染仓库列表、注册 `git.*` 工具、解析仓库标识）
是纯同步的、在请求路径上的热点，为了读一条配置额外开一个会话并不划算；
配置本身也不是业务数据，不参与租户隔离。

文件位置用 `artifact_dir`：它是部署里唯一保证**可写**的目录
（容器里工作目录往往是只读的，`backend/.env` 不能由进程自己改）。
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

DIR_NAME = "config"
FILE_NAME = "git-repository-roots.json"


def roots_file() -> Path:
    """配置文件位置：`<artifact_dir>/config/git-repository-roots.json`。"""
    return Path(settings.artifact_dir).expanduser() / DIR_NAME / FILE_NAME


def _normalize(text: str) -> Path:
    return Path(os.path.normpath(Path(text).expanduser()))


def stored_roots() -> list[Path]:
    """界面上配置的仓库根。文件不存在 / 坏了都当空列表，不影响 `.env` 那一层。"""
    path = roots_file()
    try:
        # utf-8-sig：别的编辑器存下来常带 BOM，带着 BOM 的 JSON 会让
        # json.loads 直接失败，结果是「范围突然空了」这种最难查的状态。
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return []
    except OSError as exc:
        logger.warning("读取 git 仓库范围配置失败", extra={"fields": {"path": str(path), "error": str(exc)}})
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        logger.warning("git 仓库范围配置不是合法 JSON，已忽略", extra={"fields": {"path": str(path)}})
        return []
    items = data.get("roots") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    roots: list[Path] = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            continue
        candidate = _normalize(item)
        if not candidate.is_absolute() or candidate in roots:
            continue
        roots.append(candidate)
    return roots


def validate_root(text: str) -> Path:
    """把一个用户输入的路径校验成仓库根候选。

    只做**能立刻判断**的检查：绝对路径、存在、是目录。
    是不是 git 仓库不在这里拦——允许先把父目录划进来，仓库随后再建。
    """
    raw = str(text or "").strip().strip('"').strip("'")
    if not raw:
        raise AppError(ErrorCode.VALIDATION_ERROR, "目录不能为空", status_code=422)
    candidate = _normalize(raw)
    if not candidate.is_absolute():
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"需要绝对路径：{raw}",
            status_code=422,
            details={"path": raw},
        )
    if not candidate.exists():
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"目录不存在：{candidate}",
            status_code=422,
            details={"path": str(candidate)},
        )
    if not candidate.is_dir():
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"不是目录：{candidate}",
            status_code=422,
            details={"path": str(candidate)},
        )
    return candidate


def save_roots(paths: list[str]) -> list[Path]:
    """整表替换界面配置的仓库根（`.env` 那部分不在这个文件里，改不到）。

    先写临时文件再 `os.replace`：中途失败不会留下半个 JSON，
    读到坏文件的后果是「范围突然变空」，那比报错更难排查。
    """
    roots: list[Path] = []
    seen: set[str] = set()
    for item in paths:
        candidate = validate_root(item)
        key = os.path.normcase(str(candidate))
        if key in seen:
            continue
        seen.add(key)
        roots.append(candidate)

    path = roots_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"roots": [str(item) for item in roots]}, ensure_ascii=False, indent=2)
        fd, temp = tempfile.mkstemp(dir=str(path.parent), prefix=".git-roots-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload + "\n")
            os.replace(temp, path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise
    except OSError as exc:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"保存仓库目录失败：{exc}",
            status_code=500,
        ) from exc

    logger.info(
        "已更新 git 允许的仓库目录",
        extra={"fields": {"roots": [str(item) for item in roots], "file": str(path)}},
    )
    return roots


__all__ = [
    "roots_file",
    "save_roots",
    "stored_roots",
    "validate_root",
]
