"""Agent / 专家头像：校验、落存储、读取、删除。

## 为什么只收三种位图、不收 SVG

SVG 是**可执行文档**：`<script>`、外链、`<foreignObject>` 都能把头像变成注入面。
浏览器用 `<img>` 加载 SVG 时脚本不执行，但下载/预览/未来可能出现的富渲染路径
不该为一个头像承担这种风险。所以白名单只有 PNG / JPEG / WebP，按魔数判断，
不信任 filename 或客户端声明的 content-type。

## 为什么库里只存 key

文件进 `StorageBackend`，数据库存 `avatar_key` + `content_type` + `sha256`。
`sha256` 同时是缓存键（`?v=<sha>`）与 ETag：换头像必然换 URL，不需要靠
`Cache-Control: no-cache` 去赌浏览器行为。key 里带租户与 agent id，
存储层还能按前缀清理。

## 尺寸上限

256 KB 的单文件挡不住「小体积、超大分辨率」的解压炸弹，所以再用 Pillow
校验像素边长（`AVATAR_MAX_DIMENSION`，默认 4096）。Pillow 不可用时降级为
只校验魔数与大小——这是本地部署的兜底，不是默认路径。
"""

from __future__ import annotations

import hashlib
import io
import logging
from functools import partial
from importlib import import_module

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import Agent, User, now_utc
from app.services.storage.base import StorageError
from app.services.storage.registry import get_storage_backend

_load_image = partial(import_module, "PIL.Image")


logger = logging.getLogger(__name__)

# 有头像的两类主体：Agent（机器）与 User（人）。两者的 avatar_* 列语义一致，
# 所以存取逻辑共用一份，只有存储 key 的前缀不同。
AvatarOwner = Agent | User

# 内容类型 → 扩展名。只认这三种。
ALLOWED_TYPES: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
}


def sniff_image(data: bytes) -> tuple[str, str]:
    """按魔数判断图片类型。返回 `(content_type, ext)`。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "头像只支持 PNG / JPEG / WebP",
        status_code=415,
    )


def _check_dimensions(data: bytes) -> None:
    try:
        Image = _load_image()
    except ImportError:  # pragma: no cover - 依赖缺失时的兜底
        logger.warning("Pillow 不可用，跳过头像尺寸校验")
        return
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            image.verify()
    except Exception as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "图片无法解码",
            status_code=415,
        ) from exc

    limit = max(16, int(settings.avatar_max_dimension))
    if width > limit or height > limit:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"头像边长不能超过 {limit}px（当前 {width}×{height}）",
            status_code=422,
        )


def validate_avatar(data: bytes) -> tuple[str, str, str]:
    """校验并返回 `(content_type, ext, sha256)`。"""
    if not data:
        raise AppError(ErrorCode.VALIDATION_ERROR, "头像内容为空", status_code=422)
    if len(data) > settings.avatar_max_bytes:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"头像不能超过 {settings.avatar_max_bytes // 1024} KB",
            status_code=413,
        )
    content_type, ext = sniff_image(data)
    _check_dimensions(data)
    return content_type, ext, hashlib.sha256(data).hexdigest()


def avatar_key(tenant_id: str, agent_id: str, sha256: str, ext: str) -> str:
    # key 里带租户与 agent：存储后端可以按前缀清理，也不会和产物路径打架。
    return f"avatars/{tenant_id}/{agent_id}/{sha256}.{ext}"


def user_avatar_key(tenant_id: str, user_id: str, sha256: str, ext: str) -> str:
    """人的头像单独一层前缀。

    不复用 Agent 的 `avatars/{tenant}/{id}/...`：两者 id 空间不同但都取自
    UUID，混在一起虽然不会撞车，清理时却分不出「删这个 Agent 的头像」和
    「删这个人的头像」。
    """
    return f"avatars/users/{tenant_id}/{user_id}/{sha256}.{ext}"


def _key_for(owner: AvatarOwner, sha256: str, ext: str) -> str:
    if isinstance(owner, User):
        return user_avatar_key(owner.tenant_id, owner.id, sha256, ext)
    return avatar_key(owner.tenant_id, owner.id, sha256, ext)


def store_avatar(db: Session, owner: AvatarOwner, data: bytes) -> AvatarOwner:
    """校验并写入新头像；旧文件在写入成功后删除。"""
    content_type, ext, sha256 = validate_avatar(data)
    storage = get_storage_backend()
    key = _key_for(owner, sha256, ext)
    if owner.avatar_key == key:
        # 同一个文件重复上传：内容没变，只刷新时间戳
        owner.avatar_updated_at = now_utc()
        db.commit()
        return owner

    storage.write_bytes(key, data)
    old_key = owner.avatar_key
    owner.avatar_key = key
    owner.avatar_content_type = content_type
    owner.avatar_sha256 = sha256
    owner.avatar_updated_at = now_utc()
    if old_key and old_key != key:
        try:
            storage.delete(old_key)
        except StorageError:  # 旧文件删不掉不影响新头像生效
            logger.warning("failed to delete old avatar", extra={"fields": {"key": old_key}})
    db.commit()
    return owner


def read_avatar(owner: AvatarOwner) -> tuple[bytes, str]:
    if not owner.avatar_key or not owner.avatar_content_type:
        raise AppError(ErrorCode.NOT_FOUND, "还没有头像", status_code=404)
    storage = get_storage_backend()
    try:
        data = storage.read_bytes(owner.avatar_key)
    except StorageError as exc:
        # 文件丢了/不可达：对外表现为「没有头像」，前端回退到生成头像。
        raise AppError(ErrorCode.NOT_FOUND, "头像文件不存在", status_code=404) from exc
    return data, owner.avatar_content_type


def delete_avatar(db: Session, owner: AvatarOwner) -> None:
    key = owner.avatar_key
    owner.avatar_key = None
    owner.avatar_content_type = None
    owner.avatar_sha256 = None
    owner.avatar_updated_at = None
    if key:
        try:
            get_storage_backend().delete(key)
        except StorageError:
            logger.warning("failed to delete avatar", extra={"fields": {"key": key}})
    db.commit()
