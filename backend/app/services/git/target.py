"""Git 操作目标：一个本机仓库目录。

**本版只支持本机目录。** 上游那边有「宿主目录」与「Docker 沙箱」两种执行目标，
沙箱版要在容器内跑 git；我们这里只做本机目录，**容器内执行由集成方另行接线**——
不要往这个模块里塞 docker 分支。

目标对象只回答两件事：

- 这个目录是不是 git 仓库（`is_repo`）；
- 用户给的路径有没有越出仓库根（`resolve_path`）。

**路径校验是这个模块存在的理由。** git 的路径参数一旦越界，
`git add -- ../../etc/passwd` 这类操作就可能改到仓库外的东西；
所以所有对外入口（diff / stage / unstage / discard / commit）都先过
`resolve_path`，拿不到仓库内的相对路径就直接 422，不给 git 看到。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app.core.errors import AppError, ErrorCode

# 读未跟踪文件时统计行数的上限：超大文件不逐行数，避免把内存吃满。
_MAX_READ_BYTES = 1024 * 1024


@dataclass(frozen=True)
class GitTarget:
    """一个本机 git 仓库的**根目录**。

    `root` 会被规范化成绝对路径（并去掉 `.` / `..` 之类的冗余段）。
    只传子目录是不行的——所有 git 命令都以仓库根为 cwd 执行，
    这样 git 报出来的路径和统计口径才是仓库根相对的。
    """

    root: Path

    def __post_init__(self) -> None:
        raw = Path(self.root).expanduser()
        if not raw.is_absolute():
            raw = Path.cwd() / raw
        object.__setattr__(self, "root", Path(os.path.normpath(raw)))

    @property
    def name(self) -> str:
        """仓库目录名（给日志和错误信息用）。"""
        return self.root.name

    def exists(self) -> bool:
        """目录本身在不在。"""
        return self.root.is_dir()

    def is_repo(self) -> bool:
        """这个目录是不是 git 仓库根。

        判据是存在 `.git`（目录或文件都行——worktree / 子模块里 `.git` 是文件）。
        """
        return (self.root / ".git").exists()

    def resolve_path(self, raw: str) -> str:
        """把用户给的路径规范化成**仓库内的相对路径**（posix 风格）。

        规则：

        - 空路径、绝对路径、盘符路径一律拒绝（只接受仓库相对路径）；
        - 路径里不允许 `..`；
        - 拼出的绝对路径必须仍在仓库根之内（顺带挡住符号链接越界）。

        越界或非法一律抛 422，不给 git 看到。
        """
        text = str(raw or "").strip()
        if not text:
            raise AppError(ErrorCode.VALIDATION_ERROR, "路径不能为空", status_code=422)
        if text.startswith("/") or text.startswith("\\") or os.path.isabs(text):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "路径必须是仓库内的相对路径",
                status_code=422,
            )
        if len(text) > 1 and text[1] == ":":
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "路径必须是仓库内的相对路径",
                status_code=422,
            )

        parts: list[str] = []
        for part in text.replace("\\", "/").split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    "路径不能包含 ..",
                    status_code=422,
                )
            parts.append(part)
        if not parts:
            raise AppError(ErrorCode.VALIDATION_ERROR, "路径不能为空", status_code=422)

        rel = "/".join(parts)
        # 再确认一次：拼出来的绝对路径必须落在仓库根之内（挡住符号链接越界）。
        try:
            absolute = (self.root / Path(*parts)).resolve()
            absolute.relative_to(self.root.resolve())
        except (OSError, ValueError):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"路径越出仓库范围：{rel}",
                status_code=422,
            ) from None
        return rel

    def absolute_path(self, raw: str) -> Path:
        """仓库内相对路径 → 绝对路径（已做越界校验）。"""
        return self.root / Path(self.resolve_path(raw))

    def read_text(self, raw: str) -> str | None:
        """读仓库内文件的文本（统计未跟踪文件行数用）；读不到返回 None。

        超过 `_MAX_READ_BYTES` 的文件不读——按行数统计对超大文件没有意义，
        读进来还白占内存。二进制文件（首部含 NUL）同样返回 None。
        """
        try:
            path = self.absolute_path(raw)
            if not path.is_file() or path.stat().st_size > _MAX_READ_BYTES:
                return None
            data = path.read_bytes()
        except (OSError, AppError):
            return None
        if b"\x00" in data[:8192]:
            return None
        return data.decode("utf-8", errors="replace")


def is_git_repo(root: Path | str) -> bool:
    """这个目录是不是 git 仓库根目录。"""
    try:
        return GitTarget(Path(root)).is_repo()
    except OSError:
        return False


__all__ = ["GitTarget", "is_git_repo"]
