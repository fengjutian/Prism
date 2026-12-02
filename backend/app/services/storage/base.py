"""存储后端协议。

**为什么要有这一层。** 产物落盘、技能资源落盘这两条链路以前直接写文件系统，
路径怎么拼、怎么防穿越、怎么复制，各写各的。抽象出来之后，「东西存在哪」
变成一个可插拔的实现，而「东西怎么被命名、怎么被校验」固定在协议里。

**协议的两类方法。**

- 命名空间操作（`write_bytes` / `write_from` / `read_bytes` / `exists` /
  `delete` / `list_keys` / `delete_prefix`）：只认 key，跨后端语义一致。
  key 是**相对 POSIX 路径**，校验规则见 `app/services/storage/keys.py`。
- 宿主机出口（`materialize` / `root_path`）：把 key 换成一个**真实路径**。
  这一类没法跨后端统一——产物下载要交给 `FileResponse`，输入挂载要把路径
  交给 Rust 执行器，两者都必须拿到宿主机上的真实路径。拿不到真实路径的
  后端（远端对象存储）诚实地返回 `None`，而不是编一个假的出来。

**远端后端怎么满足 `materialize`。** 远端对象本身没有本地路径，只能先落到
**受控的本地缓存目录**再交出去（见 `webdav.py`）：缓存文件名由 key 派生，
每次调用都重新下载并原子覆盖，因为远端对象会变。缓存目录不是协议的一部分，
它由具体实现自己暴露（如 `WebDavStorageBackend.cache_dir()`）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from app.core.errors import AppError, ErrorCode


@runtime_checkable
class StorageBackend(Protocol):
    """产物与技能资源的存放协议。"""

    def write_bytes(self, key: str, data: bytes) -> None:
        """把字节写到 key（父目录不存在就建）。"""
        ...

    def write_from(self, key: str, source: Path) -> None:
        """把宿主机上的文件复制到 key。

        复制语义：**只复制内容，不复制权限位**（与 `shutil.copyfile` 一致）。
        """
        ...

    def read_bytes(self, key: str) -> bytes:
        """读出 key 的内容。对象不存在时抛 `StorageError`。"""
        ...

    def exists(self, key: str) -> bool:
        """key 上有没有对象。"""
        ...

    def delete(self, key: str) -> None:
        """删掉 key 上的对象；本来就没有也算成功。"""
        ...

    def list_keys(self, prefix: str = "") -> list[str]:
        """递归列出前缀下的所有 key（返回相对根目录的 key，不是相对前缀）。"""
        ...

    def delete_prefix(self, prefix: str) -> None:
        """递归删掉一个前缀下的全部内容。"""
        ...

    def materialize(self, key: str) -> Path:
        """返回 key 对应的**宿主机真实路径**。

        这是必须的出口：下载接口要把它交给 `FileResponse`，输入挂载要把它
        交给执行器。不保证对象存在——调用方自己判断。
        """
        ...

    def root_path(self) -> Path | None:
        """返回后端根目录；拿不到真实路径的实现返回 None。"""
        ...


class StorageError(AppError):
    """存储层失败。

    继承 `AppError`：存储失败最终要变成一次可返回的响应，不该在栈顶炸成 500。
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = ErrorCode.VALIDATION_ERROR,
        status_code: int = 400,
    ) -> None:
        super().__init__(code, message, status_code=status_code)


class StorageKeyError(StorageError):
    """key 不合法：空、越界、过长、带盘符……"""
