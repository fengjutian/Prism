from enum import StrEnum
from pathlib import PurePosixPath


class ErrorCode(StrEnum):
    TOOL_EXECUTION_FAILED = "execution_failed"
    TOOL_TIMEOUT = "timeout"
    VALIDATION_ERROR = "invalid_arguments"


class AppError(ValueError):
    def __init__(self, code, message, *, status_code=422, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


def invalid(reason="Invalid input"):
    return AppError(ErrorCode.VALIDATION_ERROR, reason)


def safe_relative_path(raw):
    path = PurePosixPath(raw)
    if (
        not path.parts
        or len(raw) > 400
        or raw.strip() != raw
        or path.is_absolute()
        or ".." in path.parts
        or ":" in path.parts[0]
    ):
        return None
    return path.as_posix()
