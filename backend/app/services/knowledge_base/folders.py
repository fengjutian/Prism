"""Validation for logical knowledge folders, independent of file storage."""

from app.core.errors import AppError, ErrorCode


def validate_folder_path(path: str) -> str:
    if not path:
        return ""
    if (
        len(path) > 1024 or "\\" in path or ":" in path or any(ord(char) < 32 for char in path)
        or any(part.strip() in {"", ".", ".."} for part in path.split("/"))
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "无效的知识库目录路径", status_code=422)
    return path
