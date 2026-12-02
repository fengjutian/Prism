"""本地文件系统存储后端。

**行为必须与抽象化之前逐字节一致。** 落盘顺序照抄改造前的 `artifacts.py`：
拼路径 → `resolve()` → 包含性复检 → 建父目录 → 复制文件。复制用
`shutil.copyfile` 而不是 `copy2`：只复制内容，不复制权限位。

**key 的语义。** key 是相对 POSIX 路径，落在 `<root>/<key>`。校验走
`normalize_key`（底层就是 `safe_relative_path`），不在这里另写一套路径规则。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from app.services.storage.base import StorageError, StorageKeyError
from app.services.storage.keys import normalize_key


class LocalStorageBackend:
    """把 key 映射到 `<root>/<key>` 的本地目录。"""

    def __init__(self, root: Path) -> None:
        # 根目录立刻解析成绝对路径：后面所有的包含性复检都以它为界。
        self._root = Path(root).expanduser().resolve()

    # ---- 命名空间操作 ----

    def write_bytes(self, key: str, data: bytes) -> None:
        target = self._target(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def write_from(self, key: str, source: Path) -> None:
        target = self._target(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)

    def read_bytes(self, key: str) -> bytes:
        target = self._target(key)
        try:
            return target.read_bytes()
        except OSError as exc:
            raise StorageError(f"存储对象读不出来：{key}") from exc

    def exists(self, key: str) -> bool:
        return self._target(key).exists()

    def delete(self, key: str) -> None:
        target = self._target(key)
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            return
        target.unlink(missing_ok=True)

    def list_keys(self, prefix: str = "") -> list[str]:
        base = self._root if not prefix else self._target(prefix)
        if not base.is_dir():
            return []
        keys: list[str] = []
        # `os.walk(followlinks=False)` 而不是 `rglob`：目录软链会让 `rglob`
        # 无限递归下去。软链指向的文件也跳过——它不是一份独立的内容。
        for dirpath, _dirnames, filenames in os.walk(base, followlinks=False):
            for filename in filenames:
                path = Path(dirpath) / filename
                if path.is_symlink():
                    continue
                keys.append(path.relative_to(self._root).as_posix())
        return sorted(keys)

    def delete_prefix(self, prefix: str) -> None:
        if not prefix:
            # 空前缀等于「删掉整个根目录」——永远不做。
            return
        target = self._target(prefix)
        if target == self._root:
            raise StorageKeyError(f"不能删除存储根目录：{prefix!r}")
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)

    # ---- 宿主机出口 ----

    def materialize(self, key: str) -> Path:
        return self._target(key)

    def root_path(self) -> Path:
        return self._root

    # ---- 内部 ----

    def _target(self, key: str) -> Path:
        """把 key 换成本地路径，并做包含性复检。"""
        relative = normalize_key(key)
        if relative is None:
            raise StorageKeyError(f"非法的存储 key：{key!r}")
        target = (self._root / relative).resolve()
        if not target.is_relative_to(self._root):
            raise StorageKeyError(f"存储 key 越界：{key!r}")
        return target
