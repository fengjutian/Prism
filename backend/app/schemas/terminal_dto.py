"""受控命令控制台的请求 / 响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class TerminalCommandRead(BaseModel):
    name: str
    description: str


class TerminalCatalog(BaseModel):
    commands: list[TerminalCommandRead]
    allowed_commands: list[str]
    max_timeout_seconds: float
    max_command_chars: int


class TerminalExecRequest(BaseModel):
    command: str = Field(..., min_length=1, max_length=500)
    timeout_seconds: float | None = Field(default=None, ge=0.5, le=10)


class TerminalExecResult(BaseModel):
    command: str
    status: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    duration_ms: int = 0
    image: str
