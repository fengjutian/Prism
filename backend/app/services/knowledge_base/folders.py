"""Validation for logical knowledge folders, independent of file storage."""

from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import KnowledgeFolder


def validate_folder_path(path: str) -> str:
    if not path:
        return ""
    if (
        len(path) > 1024 or "\\" in path or ":" in path or any(ord(char) < 32 for char in path)
        or any(part.strip() in {"", ".", ".."} for part in path.split("/"))
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "无效的知识库目录路径", status_code=422)
    return path


def ensure_knowledge_folder(db: Session, base_id: str, path: str) -> bool:
    """Retain a non-root path even if it has no documents."""
    if not path:
        return False
    key = sha256(f"{base_id}/{path}".encode()).hexdigest()
    statement = select(KnowledgeFolder.id).where(KnowledgeFolder.id == key)
    if db.scalar(statement) is not None:
        return False
    try:
        with db.begin_nested():
            db.add(KnowledgeFolder(id=key, knowledge_base_id=base_id, path=path))
    except IntegrityError:
        if db.scalar(statement) is None:
            raise
        return False
    return True
