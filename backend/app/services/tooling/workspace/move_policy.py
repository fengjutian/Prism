"""Checks shared by agent preflight and replay of previously approved moves."""

from pathlib import PureWindowsPath

from app.core.errors import AppError, ErrorCode

MOVE_PURPOSE = {
    "type": "string",
    "minLength": 1,
    "maxLength": 300,
    "description": "Explain why the user's task requires this move and why the original path must change.",
}
_DOCUMENTS = {".vsdx", ".vsdm", ".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt", ".pdf", ".zip"}
_TEXT = {".html", ".htm", ".txt", ".md", ".json", ".xml", ".csv", ".js", ".css", ".svg"}


def move_error(arguments: dict, *, require_purpose: bool = False) -> AppError | None:
    source, target = arguments.get("path"), arguments.get("destination")
    if not isinstance(source, str) or not isinstance(target, str):
        return None  # Invalid argument types are handled by the tool schema.
    if PureWindowsPath(source).suffix.lower() in _DOCUMENTS and PureWindowsPath(target).suffix.lower() in _TEXT:
        return AppError(
            ErrorCode.POLICY_DENIED,
            "不能把二进制文档改名为文本或网页。改名不会转换格式，请保留原文件，使用文档工具或已有的校验结果。",
            status_code=403,
        )
    purpose = arguments.get("purpose")
    if require_purpose and (not isinstance(purpose, str) or not purpose.strip() or len(purpose) > 300):
        return AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "移动前请用 purpose 说明此操作与用户任务的关系，以及为什么必须改变原路径（限 300 字）。",
            status_code=422,
        )
    return None
