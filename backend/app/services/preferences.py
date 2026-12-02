"""个人偏好：按**租户 + 身份**存储的界面设置（语言、主题、界面密度……）。

`Preference` 继承 `TenantScoped`（仓库的结构性不变量：除 `Tenant` 外所有表都要
被 ORM 的租户过滤管到，见 `tests/test_tenancy_orm.py`），并且每处读写**另外**
显式带 `owner_key == ...` 条件——租户过滤管「哪个租户」，`owner_key` 管「租户内
的哪个人」，漏一条就是同租户内跨身份读偏好。
注意 API Key 模式下 `owner_key` 是**密钥 id**（一把密钥一个身份），
所以同一个人用两把密钥登录会看到两套偏好——这是当前身份模型的必然结果。
"""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Preference

# 键名白名单：只允许字母、数字、下划线、点、冒号、连字符，长度 1~120。
# 空白与控制字符一律拒绝——键名会出现在 URL 路径里，放开就等于放开路径穿越。
KEY_PATTERN = re.compile(r"[A-Za-z0-9_.:-]{1,120}")

# 单个值的序列化上限 64 KiB，防止有人把大 blob 塞进偏好表。
MAX_VALUE_BYTES = 64 * 1024


def _validate_key(key: str) -> None:
    """校验偏好键名。非法一律 422。"""
    if not isinstance(key, str) or KEY_PATTERN.fullmatch(key) is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"偏好键名非法：{key!r}（只允许字母、数字、下划线、点、冒号、连字符，长度 1~120）",
            status_code=422,
        )


def _encode(value: Any) -> str:
    """把值序列化成 JSON 文本。不可序列化或超限都算 422。"""
    try:
        payload = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        # TypeError：对象不可序列化；ValueError：循环引用。
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"偏好值无法序列化为 JSON：{exc}",
            status_code=422,
        ) from exc
    try:
        size = len(payload.encode("utf-8"))
    except UnicodeEncodeError as exc:
        # 落单的代理字符编不出 UTF-8 字节。
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "偏好值包含无法编码为 UTF-8 的字符",
            status_code=422,
        ) from exc
    if size > MAX_VALUE_BYTES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"偏好值超过 {MAX_VALUE_BYTES // 1024} KiB 上限（实际 {size} 字节）",
            status_code=422,
        )
    return payload


def _decode(payload: str) -> Any:
    """解析已存储的 JSON 文本。"""
    try:
        return json.loads(payload)
    except ValueError as exc:
        # 只由本服务写入，解析失败说明数据已损坏——显式报错，不静默丢数据。
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "偏好数据损坏：无法解析已存储的 JSON",
            status_code=500,
        ) from exc


class PreferenceService:
    """个人偏好的读写。

    身份标识用 `Principal.key_id`：API Key 模式下是密钥 id，OIDC 模式下是 `oidc:<sub>`。
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def get_all(self, owner_key: str) -> dict[str, Any]:
        """读某个身份的全部偏好，返回 `{键: 值}`（值是 JSON 解码后的 Python 值）。

        `Preference` 不受租户过滤保护，所以这里**必须**显式按 owner_key 过滤。
        """
        rows = self._db.scalars(
            select(Preference).where(Preference.owner_key == owner_key)
        ).all()
        result: dict[str, Any] = {}
        for row in rows:
            value = _decode(row.value_json)
            # 存的文本是 "null" 表示这个偏好已被删除：不返回。
            if value is None:
                continue
            result[row.key] = value
        return result

    def merge(self, owner_key: str, values: dict[str, Any]) -> dict[str, Any]:
        """合并写入。值为 `None` 的键表示**删除**该偏好。返回写入后的完整偏好表。

        先把所有键校验一遍再落库：一个非法键不该让同批次里的合法键也写不进去。
        """
        for key, value in values.items():
            _validate_key(key)
            if value is not None:
                _encode(value)

        for key, value in values.items():
            if value is None:
                self._db.execute(
                    delete(Preference).where(
                        Preference.owner_key == owner_key,
                        Preference.key == key,
                    )
                )
                continue
            payload = _encode(value)
            record = self._db.get(Preference, (owner_key, key))
            if record is None:
                self._db.add(
                    Preference(owner_key=owner_key, key=key, value_json=payload)
                )
            else:
                record.value_json = payload
        self._db.commit()
        return self.get_all(owner_key)

    def delete(self, owner_key: str, key: str) -> None:
        """删除一个偏好。不存在也不算错（幂等）。"""
        _validate_key(key)
        self._db.execute(
            delete(Preference).where(
                Preference.owner_key == owner_key,
                Preference.key == key,
            )
        )
        self._db.commit()
